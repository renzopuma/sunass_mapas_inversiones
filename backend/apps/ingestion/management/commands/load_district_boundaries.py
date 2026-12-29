"""Carga los límites distritales oficiales del INEI en PostGIS."""

from __future__ import annotations

import json

from django.contrib.gis.geos import GEOSGeometry
from django.core.management.base import BaseCommand, CommandError

from apps.core.models import AdministrativeUnit


class Command(BaseCommand):
    help = "Carga geometrías distritales desde un GeoJSON oficial del INEI."

    def add_arguments(self, parser):
        parser.add_argument("geojson", help="Ruta al GeoJSON de límites distritales")
        parser.add_argument(
            "--source", default="https://ide.inei.gob.pe/files/Distrito.rar"
        )

    def handle(self, *args, **options):
        try:
            with open(options["geojson"], encoding="utf-8") as stream:
                payload = json.load(stream)
        except (OSError, ValueError) as exc:
            raise CommandError(f"No se pudo leer el GeoJSON: {exc}") from exc

        updated = 0
        not_found = 0
        for feature in payload.get("features", []):
            props = feature.get("properties") or {}
            code = str(props.get("ubigeo") or "").strip()
            geometry = feature.get("geometry")
            if not code or not geometry:
                continue
            try:
                parsed = GEOSGeometry(json.dumps(geometry), srid=4326)
                if parsed.geom_type != "MultiPolygon":
                    parsed = parsed.unary_union
                parsed.srid = 4326
            except Exception:
                continue
            count = AdministrativeUnit.objects.filter(
                code=code, level="DISTRICT"
            ).update(geometry=parsed)
            if count:
                updated += count
            else:
                not_found += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Límites distritales: {updated} actualizados; "
                f"{not_found} sin correspondencia en la base."
            )
        )
