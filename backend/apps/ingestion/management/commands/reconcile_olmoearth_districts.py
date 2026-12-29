"""Reconcilia CCPP contra los límites distritales vigentes por geometría."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from django.contrib.gis.geos import GEOSGeometry
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q, Sum

from apps.core.models import CentroPoblado


class Command(BaseCommand):
    help = (
        "Agrega CCPP y población dentro de los distritos vigentes; "
        "no usa el UBIGEO histórico del CCPP como unión territorial."
    )

    def add_arguments(self, parser):
        parser.add_argument("districts_geojson", type=Path)
        parser.add_argument("output_csv", type=Path)
        parser.add_argument(
            "--fallback-csv",
            type=Path,
            help="Población oficial para distritos creados después del padrón de CCPP.",
        )

    def handle(self, *args, **options):
        districts_path: Path = options["districts_geojson"]
        output_path: Path = options["output_csv"]
        try:
            payload = json.loads(districts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"No se pudo leer el GeoJSON distrital: {exc}") from exc

        fallback = {}
        if options.get("fallback_csv"):
            try:
                with options["fallback_csv"].open(encoding="utf-8-sig", newline="") as stream:
                    for row in csv.DictReader(stream):
                        code = str(row.get("ubigeo_distrito") or "").zfill(6)
                        if code:
                            fallback[code] = row
            except OSError as exc:
                raise CommandError(f"No se pudo leer el fallback poblacional: {exc}") from exc

        universe = CentroPoblado.objects.filter(geometry__isnull=False).aggregate(
            ccpp_total=Count("id"), poblacion=Sum("poblacion")
        )

        rows = []
        seen_codes = set()
        for feature in payload.get("features", []):
            props = feature.get("properties") or {}
            code = str(props.get("UBIGEO") or props.get("ubigeo") or "").split(".")[0].zfill(6)
            geometry = feature.get("geometry")
            if not code or code == "000000" or not geometry:
                continue
            if code in seen_codes:
                raise CommandError(f"UBIGEO distrital duplicado en el GeoJSON: {code}")
            seen_codes.add(code)
            try:
                polygon = GEOSGeometry(json.dumps(geometry), srid=4326)
                if not polygon.valid:
                    polygon = polygon.buffer(0)
            except Exception as exc:  # noqa: BLE001
                raise CommandError(f"Geometría inválida para el distrito {code}: {exc}") from exc

            aggregate = CentroPoblado.objects.filter(
                geometry__coveredby=polygon,
            ).aggregate(
                ccpp_total=Count("id"),
                poblacion_distrital=Sum("poblacion"),
                ccpp_sin_poblacion=Count("id", filter=Q(poblacion__isnull=True)),
            )
            population = int(aggregate["poblacion_distrital"] or 0)
            method = "CCPP dentro del poligono distrital vigente"
            source = "BD local CentroPoblado.poblacion"
            fallback_row = fallback.get(code)
            if population == 0 and fallback_row:
                population = int(float(fallback_row["poblacion_distrital"]))
                method = fallback_row.get("metodo_poblacion") or "fuente poblacional externa"
                source = fallback_row.get("fuente_poblacion") or "fuente poblacional externa"
            rows.append({
                "ubigeo_distrito": code,
                "departamento": props.get("NOMBDEP") or props.get("departamento") or "",
                "provincia": props.get("NOMBPROV") or props.get("provincia") or "",
                "distrito": props.get("NOMBDIST") or props.get("distrito") or "",
                "poblacion_distrital": population,
                "ccpp_total": int(aggregate["ccpp_total"] or 0),
                "ccpp_sin_poblacion": int(aggregate["ccpp_sin_poblacion"] or 0),
                "metodo_poblacion": method,
                "fuente_poblacion": source,
            })

        if not rows:
            raise CommandError("El GeoJSON no contiene distritos válidos")
        rows.sort(key=lambda row: row["ubigeo_distrito"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

        ccpp_total = sum(row["ccpp_total"] for row in rows)
        population_total = sum(row["poblacion_distrital"] for row in rows)
        empty = [row["ubigeo_distrito"] for row in rows if row["poblacion_distrital"] == 0]
        self.stdout.write(
            self.style.SUCCESS(
                f"Distritos reconciliados: {len(rows):,}; CCPP asignados: {ccpp_total:,}; "
                f"población: {population_total:,}; distritos sin población: {len(empty)}."
            )
        )
        outside_count = int(universe["ccpp_total"] or 0) - ccpp_total
        outside_population = int(universe["poblacion"] or 0) - sum(
            row["poblacion_distrital"]
            for row in rows
            if row["metodo_poblacion"] == "CCPP dentro del poligono distrital vigente"
        )
        if outside_count or outside_population:
            self.stdout.write(self.style.WARNING(
                f"CCPP fuera de los límites actuales: {outside_count:,}; "
                f"población fuera de límites: {outside_population:,}."
            ))
        if empty:
            self.stdout.write(self.style.WARNING(f"Revisar distritos sin población espacial: {', '.join(empty)}"))
