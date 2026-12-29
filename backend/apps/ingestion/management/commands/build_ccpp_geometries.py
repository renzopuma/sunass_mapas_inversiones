"""Construye geometrías de CCPP a partir de manzanas INEI y Voronoi."""

from __future__ import annotations

import json
from typing import Any

import requests
from django.contrib.gis.geos import GEOSGeometry
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.core.models import ManzanaNBI2017


NBI_WFS_URL = (
    "https://geoespacial.inei.gob.pe/geoserver/Interoperabilidad/ows?"
    "service=WFS&version=1.0.0&request=GetFeature&"
    "typeName=Interoperabilidad%3Aig_pobnbi&outputFormat=application%2Fjson"
)


def text(properties: dict[str, Any], *names: str) -> str:
    for name in names:
        value = properties.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def integer(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


class Command(BaseCommand):
    help = "Carga manzanas NBI del INEI y construye coberturas de CCPP."

    def add_arguments(self, parser):
        parser.add_argument("--nbi-url", default=NBI_WFS_URL)
        parser.add_argument("--page-size", type=int, default=1000)
        parser.add_argument("--limit", type=int, default=0, help="Límite para pruebas; 0 procesa todo.")
        parser.add_argument("--timeout", type=int, default=180)
        parser.add_argument("--skip-download", action="store_true")
        parser.add_argument("--skip-voronoi", action="store_true")
        parser.add_argument("--source", default=NBI_WFS_URL)

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("La reconstrucción requiere PostgreSQL/PostGIS; SQLite no soporta este proceso.")
        page_size = options["page_size"]
        if not 1 <= page_size <= 5000:
            raise CommandError("--page-size debe estar entre 1 y 5000.")
        if options["limit"] < 0 or options["timeout"] <= 0:
            raise CommandError("--limit y --timeout deben ser positivos o cero para limit.")

        loaded = 0
        if not options["skip_download"]:
            loaded = self.download_manzanas(options)
        union_count = self.build_manzana_unions(options["source"])
        voronoi_count = 0 if options["skip_voronoi"] else self.build_voronoi_proxies(options["source"])
        self.stdout.write(self.style.SUCCESS(
            f"Geometrías CCPP: {loaded} manzanas cargadas, {union_count} uniones de manzana, "
            f"{voronoi_count} proxies Voronoi."
        ))

    def download_manzanas(self, options) -> int:
        session = requests.Session()
        session.headers.update({"User-Agent": "water-monitor-pe/0.1", "Accept": "application/json"})
        offset = 0
        loaded = 0
        limit = options["limit"]
        while True:
            remaining = limit - loaded if limit else options["page_size"]
            request_size = min(options["page_size"], remaining) if limit else options["page_size"]
            params = {
                "service": "WFS", "version": "1.0.0", "request": "GetFeature",
                "typeName": "Interoperabilidad:ig_pobnbi", "outputFormat": "application/json",
                "startIndex": offset, "maxFeatures": request_size,
            }
            try:
                response = session.get(options["nbi_url"], params=params, timeout=options["timeout"])
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise CommandError(f"No se pudo consultar WFS NBI en offset {offset}: {exc}") from exc
            features = payload.get("features", []) if isinstance(payload, dict) else []
            if not features:
                break
            rows = []
            for feature in features:
                properties = feature.get("properties") or {}
                code = text(properties, "idmanzana", "IDMANZANA", "id_manzana")
                geometry = feature.get("geometry")
                if not code or not geometry:
                    continue
                try:
                    parsed = GEOSGeometry(json.dumps(geometry), srid=4326)
                    if parsed.empty:
                        continue
                except Exception:
                    continue
                rows.append(ManzanaNBI2017(
                    codigo_manzana=code,
                    ubigeo=text(properties, "ubigeo", "UBIGEO"),
                    codigo_ccpp=text(properties, "codccpp", "CODCCPP", "codigo_ccpp"),
                    poblacion_nbi=integer(text(properties, "pobnbi", "POBNBI")),
                    geometry=parsed,
                    fuente=options["source"],
                ))
            with transaction.atomic():
                ManzanaNBI2017.objects.bulk_create(
                    rows, batch_size=500, update_conflicts=True,
                    unique_fields=["codigo_manzana"],
                    update_fields=["ubigeo", "codigo_ccpp", "poblacion_nbi", "geometry", "fuente", "fecha_carga"],
                )
            loaded += len(features)
            offset += len(features)
            self.stdout.write(f"WFS NBI: {loaded} registros procesados", ending="\r")
            if limit and loaded >= limit:
                break
            if len(features) < request_size:
                break
        self.stdout.write("")
        return loaded

    @staticmethod
    def build_manzana_unions(source: str) -> int:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                WITH grouped AS (
                    SELECT cp.id,
                           ST_Multi(ST_CollectionExtract(
                               ST_MakeValid(ST_UnaryUnion(ST_Collect(m.geometry))), 3
                           )) AS geom
                    FROM core_centropoblado cp
                    JOIN core_manzananbi2017 m
                      ON m.codigo_ccpp = cp.codigo_inei
                      OR concat(m.ubigeo, m.codigo_ccpp) = cp.codigo_inei
                    GROUP BY cp.id
                )
                UPDATE core_centropoblado cp
                   SET coverage = grouped.geom,
                       geometry_method = 'manzana_union',
                       geometry_source = %s,
                       updated_at = NOW()
                  FROM grouped
                 WHERE cp.id = grouped.id
                """,
                [source],
            )
            union_count = cursor.rowcount
            cursor.execute(
                """
                WITH grouped AS (
                    SELECT cp.id,
                           COALESCE(SUM(m.poblacion_nbi), 0) AS nbi_population,
                           COUNT(*) AS nbi_manzanas
                      FROM core_centropoblado cp
                      JOIN core_manzananbi2017 m
                        ON m.codigo_ccpp = cp.codigo_inei
                        OR concat(m.ubigeo, m.codigo_ccpp) = cp.codigo_inei
                     GROUP BY cp.id
                )
                UPDATE core_centropobladocenso2017 profile
                   SET nbi_poblacion_manzanas = grouped.nbi_population,
                       nbi_manzanas_count = grouped.nbi_manzanas
                  FROM grouped
                 WHERE profile.centro_poblado_id = grouped.id
                """
            )
            return union_count

    @staticmethod
    def build_voronoi_proxies(source: str) -> int:
        """Calcula una celda por punto dentro del límite distrital disponible."""
        with connection.cursor() as cursor:
            cursor.execute(
                """
                WITH district_points AS (
                    SELECT cp.distrito_id AS district_id,
                           ST_Collect(DISTINCT ST_SnapToGrid(cp.geometry::geometry, 0.000001)) AS points
                      FROM core_centropoblado cp
                     WHERE cp.coverage IS NULL
                       AND cp.geometry IS NOT NULL
                       AND cp.distrito_id IS NOT NULL
                     GROUP BY cp.distrito_id
                    HAVING COUNT(*) > 1
                ), district_cells AS (
                    SELECT district_id,
                           (ST_Dump(ST_VoronoiPolygons(
                               points, 0,
                               ST_Expand(ST_Envelope(points), 0.05)
                           ))).geom AS cell
                      FROM district_points
                ), assigned AS (
                    SELECT DISTINCT ON (cp.id) cp.id,
                           ST_Multi(ST_CollectionExtract(
                               ST_MakeValid(dc.cell), 3
                           )) AS geom
                      FROM core_centropoblado cp
                      JOIN district_cells dc
                        ON dc.district_id = cp.distrito_id
                       AND ST_Covers(dc.cell, cp.geometry::geometry)
                     WHERE cp.coverage IS NULL
                     ORDER BY cp.id
                )
                UPDATE core_centropoblado cp
                   SET coverage = assigned.geom,
                       geometry_method = 'voronoi_proxy',
                       geometry_source = %s,
                       updated_at = NOW()
                  FROM assigned
                 WHERE cp.id = assigned.id
                """,
                [source],
            )
            voronoi_count = cursor.rowcount
            cursor.execute(
                """
                UPDATE core_centropoblado
                   SET coverage = ST_Multi(ST_Buffer(geometry::geometry, 0.005)),
                       geometry_method = 'voronoi_proxy',
                       geometry_source = %s,
                       updated_at = NOW()
                 WHERE coverage IS NULL
                   AND geometry IS NOT NULL
                   AND distrito_id IN (
                       SELECT distrito_id
                         FROM core_centropoblado
                        WHERE coverage IS NULL AND geometry IS NOT NULL
                        GROUP BY distrito_id
                       HAVING COUNT(*) = 1
                   )
                """,
                [source],
            )
            return voronoi_count + cursor.rowcount
