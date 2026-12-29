"""Utilidades para cargas masivas de archivos institucionales."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Iterator

from django.contrib.gis.geos import GEOSGeometry, Point


def key_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def value(row: dict[str, Any], *names: str) -> Any:
    normalized = {key_name(key): item for key, item in row.items()}
    for name in names:
        item = normalized.get(key_name(name))
        if item not in (None, ""):
            return item
    return None


def integer(value_: Any) -> int | None:
    if value_ in (None, ""):
        return None
    try:
        return int(float(str(value_).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None


def number(value_: Any) -> float | None:
    if value_ in (None, ""):
        return None
    try:
        return float(str(value_).replace("%", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def json_object(value_: Any) -> dict[str, Any]:
    if isinstance(value_, dict):
        return value_
    if isinstance(value_, str) and value_.strip():
        try:
            parsed = json.loads(value_)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def iter_rows(path: Path) -> Iterator[dict[str, Any]]:
    """Lee CSV, JSON (lista/records) o GeoJSON sin asumir un proveedor."""
    if not path.exists():
        raise FileNotFoundError(path)
    suffix = path.suffix.lower()
    if suffix in {".json", ".geojson"}:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(payload, dict) and payload.get("type") == "FeatureCollection":
            for feature in payload.get("features", []):
                if not isinstance(feature, dict):
                    continue
                properties = feature.get("properties") or {}
                if isinstance(properties, dict):
                    row = dict(properties)
                    row["geometry"] = feature.get("geometry")
                    yield row
            return
        if isinstance(payload, dict) and isinstance(payload.get("records"), list):
            payload = payload["records"]
        if isinstance(payload, list):
            for row in payload:
                if isinstance(row, dict):
                    yield row
            return
        raise ValueError("El JSON debe ser una lista, records o FeatureCollection.")

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            yield dict(row)


def geometry_from_row(row: dict[str, Any]) -> Point | None:
    geometry = value(row, "geometry", "geom", "geojson")
    if isinstance(geometry, str) and geometry.strip():
        try:
            geometry = json.loads(geometry)
        except json.JSONDecodeError:
            geometry = None
    if isinstance(geometry, dict):
        parsed = GEOSGeometry(json.dumps(geometry), srid=4326)
        if parsed.geom_type != "Point":
            parsed = parsed.centroid
        parsed.srid = 4326
        return parsed
    lat = number(value(row, "latitud", "latitude", "lat"))
    lon = number(value(row, "longitud", "longitude", "lon", "lng"))
    if (
        lat is None
        or lon is None
        or (lat == 0 and lon == 0)
        or not (-90 <= lat <= 90 and -180 <= lon <= 180)
    ):
        return None
    return Point(lon, lat, srid=4326)
