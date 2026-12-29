"""Shared T2 geometry parsing and canonicalization helpers.

The helpers deliberately do not derive new territorial units.  They only
normalize the geometry type required by PostGIS and preserve the feature
identity, parent and properties supplied by the published artifact.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterator

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon


T2_LEVELS = ("t2-n1", "t2-n1_5", "t2-n2")
EXPECTED_T2_COUNTS = {"t2-n1": 130, "t2-n1_5": 642}   # FORMA (antes runner: 650)


def active_geometry_version(level: str = "t2-n1") -> str | None:
    """Versión T2 activa para ``level`` según ``T2Geometry.active`` (N1, N1.5, N2).

    Macro y región no tienen fila en ``T2Geometry``: heredan la versión activa del N1.
    Devuelve ``None`` si no hay versión activa.
    """
    from apps.catalog.models import T2Geometry

    geometry_level = level if level in {"t2-n1", "t2-n1_5", "t2-n2"} else "t2-n1"
    row = (
        T2Geometry.objects.filter(level=geometry_level, active=True)
        .order_by("-updated_at")
        .values_list("geometry_version", flat=True)
        .first()
    )
    return row or None


def properties_for_feature(feature: dict[str, Any]) -> dict[str, Any]:
    properties = feature.get("properties")
    if properties is None:
        return {}
    if not isinstance(properties, dict):
        raise ValueError("properties debe ser un objeto JSON.")
    return deepcopy(properties)


def _first_value(properties: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = properties.get(key)
        if value not in (None, ""):
            return value
    return None


def canonical_node_id(feature: dict[str, Any], properties: dict[str, Any]) -> str:
    value = _first_value(properties, "node_id", "id_nodo", "id")
    if value is None:
        value = feature.get("id")
    if value in (None, ""):
        raise ValueError("feature sin ID estable: se esperaba id_nodo/node_id o feature.id.")
    return str(value).strip()


def canonical_parent_node_id(properties: dict[str, Any], level: str) -> str | None:
    parent_keys = ["parent_node_id", "padre", "parent_id"]
    if level == "t2-n1_5":
        parent_keys.extend(["n1_canonico", "n1_sintetico"])
    elif level == "t2-n2":
        parent_keys.extend(["n1_fragmento", "n1_fragmento_original", "n1_canonico"])
    value = _first_value(properties, *parent_keys)
    return str(value).strip() if value not in (None, "") else None


def canonical_source_node_id(properties: dict[str, Any], node_id: str) -> str:
    value = _first_value(properties, "source_node_id", "id_nodo_fuente", "source_id", "id_nodo")
    return str(value).strip() if value not in (None, "") else node_id


def normalize_multipolygon(raw_geometry: dict[str, Any]) -> tuple[MultiPolygon, str]:
    if not isinstance(raw_geometry, dict):
        raise ValueError("geometry debe ser un objeto GeoJSON.")
    geometry_type = raw_geometry.get("type")
    if geometry_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError(
            f"geometría {geometry_type!r} no permitida; se esperaba Polygon o MultiPolygon."
        )
    try:
        geometry = GEOSGeometry(json.dumps(raw_geometry), srid=4326)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"geometría GeoJSON inválida: {exc}") from exc
    if geometry.srid is None:
        geometry.srid = 4326
    elif geometry.srid != 4326:
        geometry.srid = 4326

    if not geometry.valid:
        try:
            geometry = geometry.make_valid()
        except (AttributeError, ValueError) as exc:
            raise ValueError(f"geometría inválida y no reparable: {exc}") from exc
    if geometry.geom_type == "Polygon":
        geometry = MultiPolygon(geometry, srid=4326)
    elif geometry.geom_type == "MultiPolygon":
        geometry.srid = 4326
    else:
        raise ValueError(
            f"la reparación produjo {geometry.geom_type!r}; se esperaba Polygon o MultiPolygon."
        )
    if not geometry.valid:
        raise ValueError("geometría inválida después de normalizar a MultiPolygon.")
    return geometry, geometry_type


def parse_t2_feature(
    feature: dict[str, Any],
    *,
    level: str,
    source_file: str,
    feature_index: int,
    declared_crs: str = "EPSG:4326 (implicit GeoJSON CRS)",
) -> dict[str, Any]:
    if level not in T2_LEVELS:
        raise ValueError(f"nivel T2 no permitido: {level!r}")
    if not isinstance(feature, dict):
        raise ValueError("cada feature debe ser un objeto JSON.")
    properties = properties_for_feature(feature)
    node_id = canonical_node_id(feature, properties)
    parent_node_id = canonical_parent_node_id(properties, level)
    source_node_id = canonical_source_node_id(properties, node_id)
    geometry, original_geometry_type = normalize_multipolygon(feature.get("geometry"))
    metadata = {
        "source_file": source_file,
        "feature_index": feature_index,
        "input_feature_id": feature.get("id"),
        "original_geometry_type": original_geometry_type,
        "normalized_geometry_type": "MultiPolygon",
        "properties_preserved": True,
        "declared_crs": declared_crs,
    }
    return {
        "level": level,
        "node_id": node_id,
        "parent_node_id": parent_node_id,
        "source_node_id": source_node_id,
        "geometry": geometry,
        "properties": properties,
        "metadata": metadata,
    }


def iter_t2_features(path: Path, *, level: str) -> Iterator[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"no se pudo leer GeoJSON {path}: {exc}") from exc
    if data.get("type") != "FeatureCollection" or not isinstance(data.get("features"), list):
        raise ValueError(f"{path} no es un FeatureCollection válido.")
    declared_crs = _validate_declared_crs(data.get("crs"))
    for feature_index, feature in enumerate(data["features"]):
        yield parse_t2_feature(
            feature,
            level=level,
            source_file=str(path),
            feature_index=feature_index,
            declared_crs=declared_crs,
        )


def _validate_declared_crs(crs: Any) -> str:
    """Accept only the GeoJSON default CRS or explicit EPSG:4326/CRS84.

    Reprojection belongs in the artifact build pipeline, not in this
    idempotent importer.  In particular, EPSG:3857 is rejected rather than
    relabelled as 4326.
    """

    if crs in (None, {}):
        return "EPSG:4326 (implicit GeoJSON CRS)"
    if not isinstance(crs, dict):
        raise ValueError("CRS declarado no tiene formato GeoJSON válido.")
    properties = crs.get("properties") or {}
    raw_name = properties.get("name") or properties.get("href")
    if not isinstance(raw_name, str):
        raise ValueError("CRS declarado sin name/href; se requiere EPSG:4326 o CRS84 explícito.")
    normalized = raw_name.upper().replace(" ", "")
    allowed = {
        "EPSG:4326",
        "URN:OGC:DEF:CRS:EPSG::4326",
        "HTTP://WWW.OPENGIS.NET/GML/SRS/EPSG.XML#4326",
        "CRS84",
        "URN:OGC:DEF:CRS:OGC:1.3:CRS84",
        "HTTP://WWW.OPENGIS.NET/DEF/CRS/OGC/1.3/CRS84",
    }
    if normalized not in allowed:
        raise ValueError(
            f"CRS declarado {raw_name!r} no permitido. Se requiere EPSG:4326 o CRS84; "
            "no se reproyectan ni se reasignan datos (por ejemplo EPSG:3857)."
        )
    return raw_name


def default_t2_data_dir(base_dir: Path) -> Path:
    return base_dir / "data" / "mapa_t2"
