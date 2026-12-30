"""Carga los límites políticos oficiales del INEI (Censo 2017 / GeoServidor MINAM) en PostGIS local.

Nota de fuente:
  Los límites distritales, provinciales y departamentales corresponden al marco
  cartográfico oficial INEI / MINAM (Censo Nacional 2017 — CPV 2017).
"""

from __future__ import annotations

import json
from typing import Any

import requests
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.core.models import AdministrativeUnit

GEOSERVIDOR_BASE_URL = (
    "https://geoservidorperu.minam.gob.pe/arcgis/rest/services/ServicioBase/MapServer"
)


def _to_multipolygon(geometry_dict: dict[str, Any]) -> MultiPolygon | None:
    try:
        parsed = GEOSGeometry(json.dumps(geometry_dict), srid=4326)
    except Exception:
        return None
    if isinstance(parsed, Polygon):
        parsed = MultiPolygon(parsed, srid=4326)
    elif parsed.geom_type != "MultiPolygon":
        union = parsed.unary_union
        if isinstance(union, Polygon):
            parsed = MultiPolygon(union, srid=4326)
        elif isinstance(union, MultiPolygon):
            parsed = union
        else:
            return None
    parsed.srid = 4326
    return parsed


def _fetch_arcgis_geojson(
    session: requests.Session,
    layer_id: int,
    out_fields: str,
    *,
    page_size: int = 200,
    timeout: int = 60,
) -> list[dict[str, Any]]:
    url = f"{GEOSERVIDOR_BASE_URL}/{layer_id}/query"
    features: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = {
            "where": "1=1",
            "outFields": out_fields,
            "returnGeometry": "true",
            "outSR": "4326",
            "f": "geojson",
            "resultOffset": offset,
            "resultRecordCount": page_size,
        }
        resp = session.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        batch = payload.get("features") or []
        if not batch:
            break
        features.extend(batch)
        if len(batch) < page_size:
            break
        offset += len(batch)
    return features


class Command(BaseCommand):
    help = (
        "Carga geometrías oficiales INEI (distritos, provincias y departamentos) "
        "desde un GeoJSON local o directamente desde GeoServidor MINAM/INEI."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "geojson",
            nargs="?",
            default=None,
            help="Ruta opcional al GeoJSON local de límites distritales.",
        )
        parser.add_argument(
            "--from-geoservidor",
            action="store_true",
            help="Descarga capas oficiales 12 (Distrito), 13 (Provincia) y 14 (Departamento) de GeoServidor MINAM/INEI.",
        )
        parser.add_argument(
            "--source",
            default="INEI / GeoServidor MINAM · Límites Políticos Oficiales (Marco CPV 2017)",
        )

    def _upsert_unit(self, code: str, name: str, level: str, geom: MultiPolygon, parent=None) -> bool:
        obj, created = AdministrativeUnit.objects.update_or_create(
            code=code,
            defaults={
                "name": name or code,
                "level": level,
                "geometry": geom,
                **({"parent": parent} if parent is not None else {}),
            },
        )
        return created

    def _derive_parent_geometries_postgis(self) -> tuple[int, int]:
        """Deriva geometrías faltantes de PROVINCE y DEPARTMENT con ST_Multi(ST_UnaryUnion)."""
        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE core_administrativeunit p
                SET geometry = sub.geom
                FROM (
                    SELECT LEFT(d.code, 4) AS pcode,
                           ST_Multi(ST_MakeValid(ST_Union(d.geometry))) AS geom
                    FROM core_administrativeunit d
                    WHERE d.level = 'DISTRICT' AND d.geometry IS NOT NULL
                    GROUP BY LEFT(d.code, 4)
                ) sub
                WHERE p.level = 'PROVINCE' AND p.code = sub.pcode AND p.geometry IS NULL
                """
            )
            prov_updated = cur.rowcount
            cur.execute(
                """
                UPDATE core_administrativeunit dep
                SET geometry = sub.geom
                FROM (
                    SELECT LEFT(d.code, 2) AS dcode,
                           ST_Multi(ST_MakeValid(ST_Union(d.geometry))) AS geom
                    FROM core_administrativeunit d
                    WHERE d.level = 'DISTRICT' AND d.geometry IS NOT NULL
                    GROUP BY LEFT(d.code, 2)
                ) sub
                WHERE dep.level = 'DEPARTMENT' AND dep.code = sub.dcode AND dep.geometry IS NULL
                """
            )
            dep_updated = cur.rowcount
        return prov_updated, dep_updated

    def _handle_geoservidor(self) -> None:
        session = requests.Session()
        session.headers.update({"User-Agent": "water-monitor-pe/0.1", "Accept": "application/json"})

        self.stdout.write("Descargando capa 14 (Departamento) desde GeoServidor MINAM/INEI...")
        dep_features = _fetch_arcgis_geojson(session, 14, "FIRST_IDDP,NOMBDEP", page_size=50)
        dep_count = 0
        with transaction.atomic():
            for f in dep_features:
                props = f.get("properties") or {}
                code = str(props.get("FIRST_IDDP") or "").strip().zfill(2)
                name = str(props.get("NOMBDEP") or "").strip()
                geom = _to_multipolygon(f.get("geometry") or {})
                if len(code) == 2 and geom is not None:
                    self._upsert_unit(code, name, "DEPARTMENT", geom)
                    dep_count += 1

        self.stdout.write(f"Departamentos cargados: {dep_count}. Descargando capa 13 (Provincia)...")
        prov_features = _fetch_arcgis_geojson(session, 13, "FIRST_IDPR,NOMBPROV", page_size=100)
        deps_by_code = {
            u.code: u for u in AdministrativeUnit.objects.filter(level="DEPARTMENT")
        }
        prov_count = 0
        with transaction.atomic():
            for f in prov_features:
                props = f.get("properties") or {}
                code = str(props.get("FIRST_IDPR") or "").strip().zfill(4)
                name = str(props.get("NOMBPROV") or "").strip()
                geom = _to_multipolygon(f.get("geometry") or {})
                if len(code) == 4 and geom is not None:
                    self._upsert_unit(
                        code, name, "PROVINCE", geom, parent=deps_by_code.get(code[:2])
                    )
                    prov_count += 1

        self.stdout.write(f"Provincias cargadas: {prov_count}. Descargando capa 12 (Distrito)...")
        dist_features = _fetch_arcgis_geojson(
            session, 12, "IDDIST,IDPROV,IDDPTO,NOMBDIST", page_size=200
        )
        provs_by_code = {
            u.code: u for u in AdministrativeUnit.objects.filter(level="PROVINCE")
        }
        dist_count = 0
        with transaction.atomic():
            for f in dist_features:
                props = f.get("properties") or {}
                code = str(props.get("IDDIST") or "").strip().zfill(6)
                name = str(props.get("NOMBDIST") or "").strip()
                geom = _to_multipolygon(f.get("geometry") or {})
                if len(code) == 6 and geom is not None:
                    self._upsert_unit(
                        code, name, "DISTRICT", geom, parent=provs_by_code.get(code[:4])
                    )
                    dist_count += 1

        p_der, d_der = self._derive_parent_geometries_postgis()
        self.stdout.write(
            self.style.SUCCESS(
                f"Límites oficiales INEI/MINAM cargados: {dep_count} departamentos, "
                f"{prov_count} provincias (+{p_der} derivadas), {dist_count} distritos (+{d_der} dep. derivados)."
            )
        )

    def handle(self, *args, **options):
        if options["from_geoservidor"]:
            self._handle_geoservidor()
            return

        if not options["geojson"]:
            raise CommandError("Debe indicar una ruta GeoJSON o usar --from-geoservidor.")

        try:
            with open(options["geojson"], encoding="utf-8") as stream:
                payload = json.load(stream)
        except (OSError, ValueError) as exc:
            raise CommandError(f"No se pudo leer el GeoJSON: {exc}") from exc

        updated = 0
        not_found = 0
        for feature in payload.get("features", []):
            props = feature.get("properties") or {}
            code = str(
                props.get("ubigeo") or props.get("IDDIST") or props.get("UBIGEO") or ""
            ).strip().zfill(6)
            geometry = feature.get("geometry")
            if not code or not geometry:
                continue
            parsed = _to_multipolygon(geometry)
            if parsed is None:
                continue
            count = AdministrativeUnit.objects.filter(
                code=code, level="DISTRICT"
            ).update(geometry=parsed)
            if count:
                updated += count
            else:
                not_found += 1

        p_der, d_der = self._derive_parent_geometries_postgis()
        self.stdout.write(
            self.style.SUCCESS(
                f"Límites distritales: {updated} actualizados; "
                f"{not_found} sin correspondencia en la base "
                f"(derivados: +{p_der} provincias, +{d_der} departamentos)."
            )
        )
