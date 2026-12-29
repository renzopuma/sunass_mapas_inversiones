"""Descubre escenas Landsat C2 L2 antes de descargar o calcular índices.

La selección se hace por departamento y periodo. Registrar primero las escenas
evita que un proceso nacional descargue activos que nunca se utilizarán y deja
una bitácora reproducible de cobertura y nubosidad.
"""

from __future__ import annotations

import json
from datetime import date

import requests
from django.conf import settings
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon
from django.core.management.base import BaseCommand, CommandError

from apps.catalog.models import SourceAsset
from apps.core.models import AdministrativeUnit


def as_coverage(geometry):
    if not geometry:
        return None
    parsed = GEOSGeometry(json.dumps(geometry), srid=4326)
    if parsed.geom_type == "Polygon":
        parsed = MultiPolygon(parsed)
    return parsed if parsed.geom_type == "MultiPolygon" else None


class Command(BaseCommand):
    help = "Descubre escenas Landsat 8/9 Collection 2 L2 por departamento y periodo mediante STAC."

    def add_arguments(self, parser):
        parser.add_argument("--department", required=True, help="Nombre exacto del departamento.")
        parser.add_argument("--start", required=True, help="Fecha inicial YYYY-MM-DD.")
        parser.add_argument("--end", required=True, help="Fecha final YYYY-MM-DD.")
        parser.add_argument("--max-cloud", type=float, default=30.0)
        parser.add_argument("--limit", type=int, default=250)
        parser.add_argument("--endpoint", default=settings.LANDSAT_STAC_ENDPOINT)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            start = date.fromisoformat(options["start"])
            end = date.fromisoformat(options["end"])
        except ValueError as exc:
            raise CommandError("--start y --end deben usar YYYY-MM-DD.") from exc
        if start > end or options["limit"] <= 0 or not 0 <= options["max_cloud"] <= 100:
            raise CommandError("Revise rango de fechas, --limit y --max-cloud (0 a 100).")
        department = AdministrativeUnit.objects.filter(
            level="DEPARTMENT", name__iexact=options["department"]
        ).first()
        if department is None:
            raise CommandError("No existe el departamento solicitado en el catálogo territorial.")

        bbox_source = "department_boundary"
        if department.geometry:
            minx, miny, maxx, maxy = department.geometry.extent
        else:
            # Los límites oficiales se cargan inicialmente a nivel distrital.
            # Su envolvente es una consulta conservadora para STAC, no una
            # geometría sustitutiva que se publique como límite departamental.
            extents = [unit.geometry.extent for unit in AdministrativeUnit.objects.filter(
                level="DISTRICT", parent__parent=department, geometry__isnull=False
            )]
            if not extents:
                raise CommandError("El departamento no tiene límite ni distritos con geometría para consultar STAC.")
            minx = min(item[0] for item in extents)
            miny = min(item[1] for item in extents)
            maxx = max(item[2] for item in extents)
            maxy = max(item[3] for item in extents)
            bbox_source = "district_boundaries_envelope"
        payload = {
            "collections": ["landsat-c2-l2"],
            "bbox": [minx, miny, maxx, maxy],
            "datetime": f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
            "limit": options["limit"],
            "query": {"eo:cloud_cover": {"lte": options["max_cloud"]}},
        }
        try:
            response = requests.post(options["endpoint"].rstrip("/") + "/search", json=payload, timeout=60)
            response.raise_for_status()
            features = response.json().get("features", [])
        except (requests.RequestException, ValueError) as exc:
            raise CommandError(f"No se pudo consultar STAC Landsat: {exc}") from exc

        created = updated = skipped = 0
        for feature in features:
            feature_id = str(feature.get("id") or "").strip()
            properties = feature.get("properties") or {}
            if not feature_id:
                skipped += 1
                continue
            acquired = properties.get("datetime", "")[:10]
            try:
                acquired_date = date.fromisoformat(acquired)
            except ValueError:
                acquired_date = None
            cloud = properties.get("eo:cloud_cover")
            storage_uri = f"{options['endpoint'].rstrip('/')}/collections/landsat-c2-l2/items/{feature_id}"
            defaults = {
                "acquisition_date": acquired_date,
                "coverage": as_coverage(feature.get("geometry")),
                "crs": "EPSG:4326",
                "resolution": "30 m",
                "status": "RAW",
                "process_version": "landsat-discovery-v1",
                "license": "USGS Landsat Collection 2",
                "metadata": {
                    "scene_id": feature_id, "department": department.name,
                    "query_bbox_source": bbox_source,
                    "stac_endpoint": options["endpoint"].rstrip("/"),
                    "cloud_cover_pct": cloud, "stac_collection": "landsat-c2-l2",
                    "assets": {name: asset.get("href") for name, asset in (feature.get("assets") or {}).items()},
                    "stac_properties": properties,
                },
            }
            if options["dry_run"]:
                created += int(not SourceAsset.objects.filter(source="USGS Landsat", product="Collection 2 Level-2", version="landsat-c2-l2", storage_uri=storage_uri).exists())
                updated += int(SourceAsset.objects.filter(source="USGS Landsat", product="Collection 2 Level-2", version="landsat-c2-l2", storage_uri=storage_uri).exists())
                continue
            _, was_created = SourceAsset.objects.update_or_create(
                source="USGS Landsat", product="Collection 2 Level-2", version="landsat-c2-l2",
                storage_uri=storage_uri, defaults=defaults,
            )
            created += int(was_created)
            updated += int(not was_created)
        self.stdout.write(self.style.SUCCESS(
            f"Landsat: {len(features)} escenas candidatas; {created} nuevas, {updated} actualizadas, {skipped} omitidas."
        ))
