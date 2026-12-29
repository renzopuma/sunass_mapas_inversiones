"""Carga el padrón georreferenciado de centros poblados publicado por GeoPerú."""

from __future__ import annotations

from typing import Any

import requests
from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.catalog.models import SourceAsset
from apps.core.models import AdministrativeUnit, CentroPoblado, CentroPobladoCenso2017
from apps.ingestion.loaders import integer


DEFAULT_PAGE_SIZE = 1000
SOURCE_NAME = "INEI · GeoPerú · Centros poblados (población censada)"

# La capa geográfica nacional de GeoPerú publica población censada y variables
# agregadas del padrón, pero no las tablas C2/C5 completas del Censo 2017.
# Estos campos se dejan explícitamente nulos hasta cargar la extracción
# definitiva de INEI/REDATAM, evitando conservar valores de fixtures o de otra
# fuente con una apariencia de dato oficial de GeoPerú.
CENSUS_FIELDS_NOT_PUBLISHED_BY_LAYER = (
    "viviendas_ocupantes_presentes",
    "hogares_particulares_ocupantes_presentes",
    "viviendas_agua_respuesta",
    "viviendas_saneamiento_respuesta",
    "hogares_nbi_evaluables",
    "personas_25mas_educacion_respuesta",
    "agua_red_publica_pct",
    "agua_red_publica_dentro_pct",
    "agua_red_publica_fuera_pct",
    "agua_pilon_pct",
    "agua_fuera_red_pct",
    "agua_servicio_diario_pct",
    "desague_red_publica_pct",
    "saneamiento_alternativo_pct",
    "sin_disposicion_sanitaria_pct",
    "nbi_poblacion_al_menos_una_pct",
    "nbi_poblacion_dos_o_mas_pct",
    "nbi_hogares_vivienda_inadecuada_pct",
    "nbi_hogares_hacinamiento_pct",
    "nbi_hogares_saneamiento_pct",
    "nbi_hogares_inasistencia_escolar_pct",
    "nbi_hogares_dependencia_economica_pct",
    "educacion_promedio_anios_25mas",
    "educacion_baja_25mas_pct",
)


def text(properties: dict[str, Any], *names: str) -> str:
    for name in names:
        value = properties.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def point_from_feature(feature: dict[str, Any]) -> Point | None:
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
        return None
    try:
        lon, lat = float(coordinates[0]), float(coordinates[1])
    except (TypeError, ValueError):
        return None
    if (lon == 0 and lat == 0) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        return None
    return Point(lon, lat, srid=4326)


class Command(BaseCommand):
    help = "Carga centros poblados y población censada INEI desde un servicio ArcGIS de GeoPerú."

    def add_arguments(self, parser):
        parser.add_argument("--url", default=settings.INEI_GEOPERU_ARCGIS_URL)
        parser.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
        parser.add_argument("--limit", type=int, default=0, help="Limita filas para una prueba; 0 carga todo.")
        parser.add_argument("--timeout", type=int, default=120)
        parser.add_argument("--source", default=SOURCE_NAME)

    def handle(self, *args, **options):
        page_size = options["page_size"]
        limit = options["limit"]
        timeout = options["timeout"]
        if not 1 <= page_size <= 1000:
            raise CommandError("--page-size debe estar entre 1 y 1000.")
        if limit < 0 or timeout <= 0:
            raise CommandError("--limit no puede ser negativo y --timeout debe ser positivo.")

        query_url = options["url"].rstrip("/") + "/query"
        session = requests.Session()
        session.headers.update({"User-Agent": "water-monitor-pe/0.1", "Accept": "application/json"})
        offset = 0
        received = created = updated = skipped = with_geometry = 0
        profile_created = profile_updated = 0
        administrative_units: dict[str, AdministrativeUnit] = {}

        while True:
            remaining = limit - received if limit else page_size
            request_size = min(page_size, remaining) if limit else page_size
            params = {
                "where": "1=1",
                "outFields": "*",
                "returnGeometry": "true",
                "outSR": "4326",
                "resultOffset": str(offset),
                "resultRecordCount": str(request_size),
                "f": "geojson",
            }
            try:
                response = session.get(query_url, params=params, timeout=timeout)
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise CommandError(f"No se pudo consultar GeoPerú en offset {offset}: {exc}") from exc
            if isinstance(payload, dict) and payload.get("error"):
                raise CommandError(f"GeoPerú devolvió un error: {payload['error']}")

            features = payload.get("features", []) if isinstance(payload, dict) else []
            if not isinstance(features, list):
                raise CommandError("La respuesta GeoPerú no contiene una lista válida de features.")
            if not features:
                break

            page_metrics = self.persist_page(
                features,
                source=options["source"],
                administrative_units=administrative_units,
            )
            received += page_metrics["received"]
            created += page_metrics["created"]
            updated += page_metrics["updated"]
            skipped += page_metrics["skipped"]
            with_geometry += page_metrics["with_geometry"]
            profile_created += page_metrics["profile_created"]
            profile_updated += page_metrics["profile_updated"]
            offset += len(features)
            self.stdout.write(f"GeoPerú INEI: {received} registros procesados", ending="\r")

            if limit and received >= limit:
                break
            if len(features) < request_size or not payload.get("exceededTransferLimit"):
                break

        SourceAsset.objects.update_or_create(
            source="INEI",
            product="Centros poblados (población censada) · GeoPerú",
            version="Censo 2017",
            storage_uri=options["url"],
            defaults={
                "crs": "EPSG:4326",
                "license": "Fuente pública institucional; verificar términos de uso del servicio.",
                "status": "PROCESSED",
                "process_version": "water-monitor-pe/0.1",
                "metadata": {
                    "url": options["url"],
                    "records_processed": received,
                    "centros_poblados_created": created,
                    "centros_poblados_updated": updated,
                    "profiles_created": profile_created,
                    "profiles_updated": profile_updated,
                    "with_geometry": with_geometry,
                },
            },
        )
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS(
            "INEI GeoPerú: {0} procesados, {1} nuevos, {2} actualizados, "
            "{3} perfiles Censo nuevos, {4} actualizados, {5} omitidos, {6} con geometría.".format(
                received, created, updated, profile_created, profile_updated, skipped, with_geometry
            )
        ))

    @staticmethod
    @transaction.atomic
    def persist_page(
        features: list[dict[str, Any]],
        *,
        source: str,
        administrative_units: dict[str, AdministrativeUnit],
    ) -> dict[str, int]:
        rows: dict[str, tuple[dict[str, Any], Point | None]] = {}
        skipped = 0
        for feature in features:
            properties = feature.get("properties") or {}
            code = text(properties, "idccpp_17", "idccpp__18", "idccpp_171")
            if not code:
                skipped += 1
                continue
            rows[code] = (properties, point_from_feature(feature))

        def admin(level: str, code: str, name: str, parent: AdministrativeUnit | None = None) -> AdministrativeUnit | None:
            if not code:
                return None
            cached = administrative_units.get(code)
            if cached is not None:
                return cached
            obj, _ = AdministrativeUnit.objects.update_or_create(
                code=code,
                defaults={"name": name or code, "level": level, "parent": parent},
            )
            administrative_units[code] = obj
            return obj

        codes = list(rows)
        existing = {
            obj.codigo_inei: obj
            for obj in CentroPoblado.objects.filter(codigo_inei__in=codes)
        }
        to_create: list[CentroPoblado] = []
        to_update: list[CentroPoblado] = []
        prepared: list[tuple[CentroPoblado, dict[str, Any]]] = []
        for code, (properties, geometry) in rows.items():
            ubigeo = text(properties, "ubigeo", "ubigeo_1")
            department = admin("DEPARTMENT", ubigeo[:2], text(properties, "departamen", "departam_1"))
            province = admin("PROVINCE", ubigeo[:4], text(properties, "provincia", "provinci_1"), department)
            district = admin("DISTRICT", ubigeo[:6], text(properties, "distrito", "distrito_1"), province)
            defaults = {
                "nombre": text(properties, "nomccpp_17", "nomccpp")[:200] or code,
                "tipo": None,
                "departamento": department,
                "provincia": province,
                "distrito": district,
                "ubigeo": ubigeo,
                "geometry": geometry,
                "poblacion": integer(properties.get("pob_total")),
                "viviendas": None,
                "altitud_msnm": None,
                "fuente": source,
                "anio_referencia": 2017,
            }
            obj = existing.get(code)
            if obj is None:
                obj = CentroPoblado(codigo_inei=code, **defaults)
                to_create.append(obj)
            else:
                for field, value_ in defaults.items():
                    setattr(obj, field, value_)
                to_update.append(obj)
            prepared.append((obj, properties))

        CentroPoblado.objects.bulk_create(to_create, batch_size=1000)
        if to_update:
            CentroPoblado.objects.bulk_update(
                to_update,
                [
                    "nombre", "tipo", "departamento", "provincia", "distrito", "ubigeo",
                    "geometry", "poblacion", "viviendas", "altitud_msnm", "fuente",
                    "anio_referencia", "updated_at",
                ],
                batch_size=1000,
            )

        profile_existing = {
            profile.centro_poblado_id: profile
            for profile in CentroPobladoCenso2017.objects.filter(
                centro_poblado_id__in=[obj.pk for obj, _ in prepared]
            )
        }
        profiles_create: list[CentroPobladoCenso2017] = []
        profiles_update: list[CentroPobladoCenso2017] = []
        for obj, properties in prepared:
            defaults = {
                "anio_censo": 2017,
                "nivel_geografico": "CENTRO_POBLADO",
                "poblacion_censada": integer(properties.get("pob_total")),
                "raw_variables": properties,
                "fuente": source,
            }
            defaults.update({field: None for field in CENSUS_FIELDS_NOT_PUBLISHED_BY_LAYER})
            profile = profile_existing.get(obj.pk)
            if profile is None:
                profiles_create.append(CentroPobladoCenso2017(centro_poblado=obj, **defaults))
            elif not profile.fuente or profile.fuente == source:
                for field, value_ in defaults.items():
                    setattr(profile, field, value_)
                profiles_update.append(profile)
            # No reemplazar un perfil cargado desde Censo 2017/REDATAM: la
            # capa GeoPerú actualiza el catálogo geográfico, pero no debe
            # borrar indicadores oficiales de una fuente más completa.
        CentroPobladoCenso2017.objects.bulk_create(profiles_create, batch_size=1000)
        if profiles_update:
            CentroPobladoCenso2017.objects.bulk_update(
                profiles_update,
                ["anio_censo", "nivel_geografico", "poblacion_censada", "raw_variables", "fuente", "fecha_carga"],
                batch_size=1000,
            )
        return {
            "received": len(rows),
            "created": len(to_create),
            "updated": len(to_update),
            "skipped": skipped,
            "with_geometry": sum(geometry is not None for _, geometry in ((feature, point_from_feature(feature)) for feature in features)),
            "profile_created": len(profiles_create),
            "profile_updated": len(profiles_update),
        }
