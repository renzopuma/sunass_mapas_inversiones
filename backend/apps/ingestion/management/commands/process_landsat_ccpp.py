"""Genera compuestos ópticos Landsat mensuales a nivel de punto CCPP.

El primer producto usa el píxel claro más cercano al punto censal. Es una señal
de contexto territorial; no debe interpretarse como promedio del polígono CCPP
ni como medición de infraestructura. La ampliación a buffers usa el mismo
catálogo de escenas y publica otro ``aggregation_scope``.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from math import sqrt
from statistics import fmean

import rasterio
import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rasterio.sample import sample_gen
from rasterio.warp import transform

from apps.catalog.environmental import ENVIRONMENTAL_INDICATORS
from apps.catalog.models import IndicatorType, IndicatorValue, SourceAsset
from apps.core.models import AdministrativeUnit, CentroPoblado


OPTICAL_CODES = ("ndvi", "ndwi", "ndmi", "mndwi")
LANDSAT_SCALE = 0.0000275
LANDSAT_OFFSET = -0.2
INVALID_QA_BITS = 0b00111111  # fill, cloud, cirrus, shadow, snow y cloud dilated


def scaled(value: float) -> float:
    return float(value) * LANDSAT_SCALE + LANDSAT_OFFSET


def normalized_difference(first: float, second: float) -> float | None:
    denominator = first + second
    if abs(denominator) < 1e-12:
        return None
    result = (first - second) / denominator
    return max(-1.0, min(1.0, result))


def scene_band_url(asset: SourceAsset, key: str) -> str | None:
    return (asset.metadata.get("assets") or {}).get(key)


def signed_url(url: str, stac_endpoint: str) -> str:
    """Solicita una SAS temporal solo para activos de Planetary Computer."""
    if "planetarycomputer.microsoft.com" not in stac_endpoint:
        return url
    response = requests.get(settings.PLANETARY_COMPUTER_SAS_ENDPOINT, params={"href": url}, timeout=30)
    response.raise_for_status()
    return response.json().get("href") or url


class Command(BaseCommand):
    help = "Procesa escenas Landsat registradas y publica NDVI/NDWI/NDMI/MNDWI mensuales por punto CCPP."

    def add_arguments(self, parser):
        parser.add_argument("--department", required=True, help="Nombre exacto del departamento.")
        parser.add_argument("--month", required=True, help="Mes de composición YYYY-MM.")
        parser.add_argument("--max-scenes", type=int, default=40)
        parser.add_argument("--limit-ccpp", type=int, default=0, help="Límite de CCPP para validación o ejecución por lote.")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            month_start = date.fromisoformat(options["month"] + "-01")
        except ValueError as exc:
            raise CommandError("--month debe usar formato YYYY-MM.") from exc
        if month_start.month == 12:
            month_end = date(month_start.year + 1, 1, 1)
        else:
            month_end = date(month_start.year, month_start.month + 1, 1)
        department = AdministrativeUnit.objects.filter(level="DEPARTMENT", name__iexact=options["department"]).first()
        if department is None:
            raise CommandError("Departamento no encontrado.")
        scenes = list(SourceAsset.objects.filter(
            source="USGS Landsat", product="Collection 2 Level-2",
            acquisition_date__gte=month_start, acquisition_date__lt=month_end,
            metadata__department=department.name,
            metadata__stac_endpoint=settings.LANDSAT_STAC_ENDPOINT.rstrip("/"),
        ).order_by("acquisition_date")[:options["max_scenes"]])
        if not scenes:
            raise CommandError("No hay escenas Landsat descubiertas para este departamento y mes.")
        centres = list(CentroPoblado.objects.filter(
            departamento=department, geometry__isnull=False
        ).order_by("codigo_inei").only("id", "codigo_inei", "geometry"))
        if not centres:
            raise CommandError("No hay CCPP con punto geográfico para este departamento.")

        values: dict[int, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        used_scenes = []
        failures = []
        for scene in scenes:
            urls = {key: scene_band_url(scene, key) for key in ("red", "green", "nir08", "swir16", "qa_pixel")}
            if not all(urls.values()):
                failures.append({"scene_id": scene.metadata.get("scene_id"), "reason": "bandas_requeridas_ausentes"})
                continue
            # Evita pedir bloques remotos para CCPP fuera de la huella de la
            # escena; una consulta departamental puede abarcar varias rutas.
            scene_centres = [cp for cp in centres if scene.coverage and scene.coverage.contains(cp.geometry)]
            if options["limit_ccpp"]:
                scene_centres = scene_centres[:options["limit_ccpp"]]
            if not scene_centres:
                continue
            try:
                urls = {key: signed_url(url, scene.metadata.get("stac_endpoint", "")) for key, url in urls.items()}
                with rasterio.Env(), rasterio.open(urls["red"]) as red_src, \
                        rasterio.open(urls["green"]) as green_src, rasterio.open(urls["nir08"]) as nir_src, \
                        rasterio.open(urls["swir16"]) as swir_src, rasterio.open(urls["qa_pixel"]) as qa_src:
                    lons = [cp.geometry.x for cp in scene_centres]
                    lats = [cp.geometry.y for cp in scene_centres]
                    xs, ys = transform("EPSG:4326", red_src.crs, lons, lats)
                    ordered = sorted(zip(scene_centres, xs, ys), key=lambda item: (item[1], item[2]))
                    scene_centres = [item[0] for item in ordered]
                    coordinates = [(item[1], item[2]) for item in ordered]
                    # El orden espacial reduce de forma importante las lecturas
                    # HTTP Range sobre Cloud Optimized GeoTIFF.
                    red_samples = list(sample_gen(red_src, coordinates, masked=True))
                    green_samples = list(sample_gen(green_src, coordinates, masked=True))
                    nir_samples = list(sample_gen(nir_src, coordinates, masked=True))
                    swir_samples = list(sample_gen(swir_src, coordinates, masked=True))
                    qa_samples = list(sample_gen(qa_src, coordinates, masked=True))
                used_scenes.append(scene)
                for cp, red_raw, green_raw, nir_raw, swir_raw, qa_raw in zip(
                    scene_centres, red_samples, green_samples, nir_samples, swir_samples, qa_samples
                ):
                    samples = (red_raw, green_raw, nir_raw, swir_raw, qa_raw)
                    if any(getattr(sample, "mask", False).all() for sample in samples):
                        continue
                    red, green, nir, swir, qa = (float(sample[0]) for sample in samples)
                    if int(qa) & INVALID_QA_BITS:
                        continue
                    red, green, nir, swir = map(scaled, (red, green, nir, swir))
                    measures = {
                        "ndvi": normalized_difference(nir, red),
                        "ndwi": normalized_difference(green, nir),
                        "ndmi": normalized_difference(nir, swir),
                        "mndwi": normalized_difference(green, swir),
                    }
                    for code, result in measures.items():
                        if result is not None:
                            values[cp.pk][code].append(result)
            except Exception as exc:  # una escena fallida no invalida todo el compuesto
                failures.append({"scene_id": scene.metadata.get("scene_id"), "reason": str(exc)[:300]})

        if not used_scenes:
            detail = failures[0]["reason"] if failures else "sin escenas dentro de las huellas registradas"
            raise CommandError(f"Ninguna escena pudo procesarse; revise acceso a COG, bandas y GDAL. Primer detalle: {detail}")
        with transaction.atomic():
            composite, _ = SourceAsset.objects.update_or_create(
                source="USGS Landsat", product="Compuesto óptico mensual CCPP", version="landsat-c2-l2-v1",
                storage_uri=f"derived://landsat/ccpp/{department.code}/{options['month']}",
                defaults={"acquisition_date": month_start, "crs": "EPSG:4326", "resolution": "30 m",
                          "status": "PROCESSED", "process_version": "landsat-ccpp-point-v1",
                          "license": "USGS Landsat Collection 2",
                          "metadata": {"department": department.name, "month": options["month"],
                                       "aggregation_scope": "CENTRO_POBLADO_PUNTO", "input_scene_ids": [item.metadata.get("scene_id") for item in used_scenes],
                                       "failed_scenes": failures, "cloud_mask": "QA_PIXEL bits 0-5 clear"}},
            )
            types = {code: IndicatorType.objects.update_or_create(code=code, defaults=ENVIRONMENTAL_INDICATORS[code])[0] for code in OPTICAL_CODES}
            published = 0
            for cp in centres:
                for code, series in values.get(cp.pk, {}).items():
                    mean = fmean(series)
                    variance = fmean([(item - mean) ** 2 for item in series])
                    IndicatorValue.objects.update_or_create(
                        centro_poblado=cp, indicator_type=types[code], aggregation_scope="CENTRO_POBLADO_PUNTO", date=month_start,
                        defaults={"mean_value": mean, "min_value": min(series), "max_value": max(series),
                                  "std_value": sqrt(variance), "sample_count": len(series), "quality_flag": "CLEAR_PIXEL",
                                  "confidence": min(1.0, len(series) / 3), "source_asset": composite},
                    )
                    published += 1
            if options["dry_run"]:
                transaction.set_rollback(True)
        prefix = "Simulación: " if options["dry_run"] else ""
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}Landsat {options['month']}: {published} indicadores publicados para {len(values)} CCPP; "
            f"{len(used_scenes)}/{len(scenes)} escenas utilizables."
        ))
