"""QA contractual para la implementación T2/PostGIS compartida.

Los nombres de modelos, niveles, campos, comando y endpoint están sincronizados
con ``../postgis-t2-implementacion``:

* ``apps.catalog.models.T2Geometry``;
* ``apps.catalog.models.TerritorialRainfallDaily``;
* niveles ``t2-n1``, ``t2-n1_5`` y ``t2-n2``;
* ``node_id``/``parent_node_id``;
* ``apps.catalog.management.commands.import_t2_geojson``;
* ``GET /api/olmoearth/metrics/rainfall/``.

La suite no descarga PISCO. Las pruebas de importación y API usan fixtures
sintéticos; las pruebas ORM requieren PostGIS real.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.gis.geos import GEOSGeometry
from django.core.management import call_command
from django.core.management.base import CommandError


GEOMETRY_VERSION = "t2-v2"
RAINFALL_URL = "/api/olmoearth/metrics/rainfall/"


def _require_models():
    try:
        from apps.catalog.models import T2Geometry, TerritorialRainfallDaily
    except (ImportError, AttributeError) as exc:
        pytest.fail(
            "RED esperado: faltan apps.catalog.models.T2Geometry y/o "
            "apps.catalog.models.TerritorialRainfallDaily "
            f"({exc}). Ver docs/qa/plan_postgis_t2_lluvia_y_pruebas.md.",
            pytrace=False,
        )
    return T2Geometry, TerritorialRainfallDaily


def _require_import_command():
    try:
        from apps.catalog.management.commands.import_t2_geojson import Command
    except (ImportError, AttributeError) as exc:
        pytest.fail(
            "RED esperado: falta apps.catalog.management.commands.import_t2_geojson "
            f"({exc}). La importación debe ser idempotente y transaccional.",
            pytrace=False,
        )
    return Command


def _multipolygon_feature(
    node_id: str,
    parent_node_id: str,
    level: str,
    *,
    legacy_properties: bool = False,
) -> dict:
    """Fixture con dos partes para detectar unions y pérdida de identidad."""
    properties = {
        "node_id": node_id,
        "parent_node_id": parent_node_id,
        "level": level,
        "source_node_id": node_id,
        "propiedad_auditable": "fixture",
    }
    if legacy_properties:
        properties.update({"id_nodo": node_id, "padre": parent_node_id, "nivel": level})
    return {
        "type": "Feature",
        "id": node_id,
        "properties": properties,
        "geometry": {
            "type": "MultiPolygon",
            "coordinates": [
                [[[0, 0], [1, 0], [1, 1], [0, 0]]],
                [[[2, 0], [3, 0], [3, 1], [2, 0]]],
            ],
        },
    }


def _write_geojson(path: Path, features: list[dict], epsg: int = 4326) -> Path:
    payload = {
        "type": "FeatureCollection",
        "name": "t2-fixture",
        "crs": {"type": "name", "properties": {"name": f"EPSG:{epsg}"}},
        "features": features,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _clear_t2_caches(module) -> None:
    for name in ("_read_geojson", "_prepared_features", "_cached_layer_payload"):
        function = getattr(module, name, None)
        if function is not None and hasattr(function, "cache_clear"):
            function.cache_clear()


def _create_rainfall(**overrides):
    _, TerritorialRainfallDaily = _require_models()
    common = {
        "level": "t2-n1",
        "node_id": "AMAZONAS_1",
        "parent_node_id": "AMAZONAS",
        "observed_date": date(2026, 1, 15),
        "index_code": "rainfall",
        "product": "PISCO-SENAMHI diario",
        "product_version": "v1",
        "aggregation_scope": "T2_GEOMETRY",
        "value_mm": 0,
        "valid_area_pct": 100,
        "n_cells": 1,
        "quality": "VALID",
        "missing_reason": "",
        "formula_version": "rasterio-mask-v1",
        "geometry_version": GEOMETRY_VERSION,
    }
    common.update(overrides)
    return TerritorialRainfallDaily.objects.create(**common)


def test_t2_models_match_shared_implementation_contract():
    T2Geometry, TerritorialRainfallDaily = _require_models()

    geometry_fields = {field.name: field for field in T2Geometry._meta.get_fields()}
    assert {
        "level",
        "node_id",
        "parent_node_id",
        "source_node_id",
        "geometry",
        "geometry_version",
        "properties",
        "metadata",
        "active",
    } <= geometry_fields.keys()
    assert geometry_fields["geometry"].__class__.__name__ == "MultiPolygonField"
    assert geometry_fields["geometry"].srid == 4326
    assert {choice[0] for choice in geometry_fields["level"].choices} == {
        "t2-n1",
        "t2-n1_5",
        "t2-n2",
    }

    rainfall_fields = {
        field.name: field for field in TerritorialRainfallDaily._meta.get_fields()
    }
    assert {
        "level",
        "node_id",
        "parent_node_id",
        "observed_date",
        "index_code",
        "product",
        "product_version",
        "source_asset",
        "value_mm",
        "anomaly_pct",
        "baseline_product",
        "mixed_product",
        "valid_area_pct",
        "n_cells",
        "quality",
        "missing_reason",
        "formula_version",
        "geometry_version",
    } <= rainfall_fields.keys()
    assert rainfall_fields["value_mm"].null is True
    assert rainfall_fields["missing_reason"].null is False


@pytest.mark.django_db
def test_imported_national_geometry_counts_and_parent_integrity():
    """El backfill real debe dejar 130 N1 canónicos y 650 N1.5 originales."""
    T2Geometry, _ = _require_models()
    version = os.environ.get("T2_GEOMETRY_VERSION", GEOMETRY_VERSION)
    rows = list(
        T2Geometry.objects.filter(
            geometry_version=version,
            active=True,
            level__in=["t2-n1", "t2-n1_5"],
        ).order_by("level", "node_id")
    )
    assert rows, (
        f"RED esperado: no hay backfill T2 activo para geometry_version={version!r}; "
        "ejecute import_t2_geojson antes de validar el conteo nacional."
    )
    n1 = [row for row in rows if row.level == "t2-n1"]
    n15 = [row for row in rows if row.level == "t2-n1_5"]
    assert len(n1) == 130
    assert len(n15) == 650
    assert len({row.node_id for row in n1}) == 130
    assert len({row.node_id for row in n15}) == 650

    n1_ids = {row.node_id for row in n1}
    assert all(row.parent_node_id for row in n1)
    assert all(row.parent_node_id for row in n15)
    assert {row.parent_node_id for row in n15} <= n1_ids
    assert all(row.node_id not in n1_ids for row in n15)

    children_per_n1: dict[str, int] = {}
    for row in n15:
        children_per_n1[row.parent_node_id] = children_per_n1.get(row.parent_node_id, 0) + 1
    assert set(children_per_n1) == n1_ids
    assert set(children_per_n1.values()) == {5}


@pytest.mark.django_db
def test_import_command_is_idempotent_and_does_not_union_features(tmp_path):
    """Repetir el comando no duplica filas ni combina dos MultiPolygon fuente."""
    _require_import_command()
    T2Geometry, _ = _require_models()
    n1_source = _write_geojson(
        tmp_path / "n1-fixture.geojson",
        [
            _multipolygon_feature("AMAZONAS_1", "AMAZONAS", "t2-n1"),
            _multipolygon_feature("AMAZONAS_2", "AMAZONAS", "t2-n1"),
        ],
    )
    n15_source = _write_geojson(
        tmp_path / "n1_5-fixture.geojson",
        [_multipolygon_feature("AMAZONAS_1.1", "AMAZONAS_1", "t2-n1_5")],
    )
    options = {
        "n1_file": str(n1_source),
        "n1_5_file": str(n15_source),
        "geometry_version": "fixture-v1",
        "allow_count_mismatch": True,
    }
    call_command("import_t2_geojson", **options)
    first = list(
        T2Geometry.objects.filter(geometry_version="fixture-v1").order_by("level", "node_id")
    )
    first_pks = [row.pk for row in first]
    call_command("import_t2_geojson", **options)
    second = list(
        T2Geometry.objects.filter(geometry_version="fixture-v1").order_by("level", "node_id")
    )

    assert len(first) == len(second) == 3
    assert [row.pk for row in second] == first_pks
    assert {row.node_id for row in second if row.level == "t2-n1"} == {
        "AMAZONAS_1",
        "AMAZONAS_2",
    }
    assert {row.node_id for row in second if row.level == "t2-n1_5"} == {"AMAZONAS_1.1"}
    assert all(row.geometry.geom_type == "MultiPolygon" for row in second)
    assert all(row.properties["propiedad_auditable"] == "fixture" for row in second)
    assert {row.source_node_id for row in second} == {
        "AMAZONAS_1",
        "AMAZONAS_2",
        "AMAZONAS_1.1",
    }


@pytest.mark.django_db
def test_import_command_preserves_n15_ids_and_rejects_non_4326(tmp_path):
    _require_import_command()
    T2Geometry, _ = _require_models()
    n15_source = _write_geojson(
        tmp_path / "n1_5-fixture.geojson",
        [
            _multipolygon_feature("AMAZONAS_1.1", "AMAZONAS_1", "t2-n1_5"),
            _multipolygon_feature("AMAZONAS_1.2", "AMAZONAS_1", "t2-n1_5"),
        ],
    )
    n1_source = _write_geojson(
        tmp_path / "n1-fixture.geojson",
        [_multipolygon_feature("AMAZONAS_1", "AMAZONAS", "t2-n1")],
    )
    call_command(
        "import_t2_geojson",
        n1_file=str(n1_source),
        n1_5_file=str(n15_source),
        geometry_version="fixture-n15",
        allow_count_mismatch=True,
    )
    rows = list(T2Geometry.objects.filter(geometry_version="fixture-n15"))
    assert {row.node_id for row in rows if row.level == "t2-n1_5"} == {
        "AMAZONAS_1.1",
        "AMAZONAS_1.2",
    }
    assert {row.parent_node_id for row in rows if row.level == "t2-n1_5"} == {"AMAZONAS_1"}

    bad_crs = _write_geojson(
        tmp_path / "bad-crs.geojson",
        [_multipolygon_feature("AMAZONAS_3", "AMAZONAS", "t2-n1")],
        epsg=3857,
    )
    with pytest.raises(CommandError, match="4326|CRS|crs"):
        call_command(
            "import_t2_geojson",
            n1_file=str(bad_crs),
            n1_5_file=str(n15_source),
            geometry_version="fixture-bad-crs",
            allow_count_mismatch=True,
        )
    assert not T2Geometry.objects.filter(geometry_version="fixture-bad-crs").exists()


@pytest.mark.django_db
def test_t2_levels_are_isolated_in_queries_including_legacy_n2():
    T2Geometry, _ = _require_models()
    geometry = GEOSGeometry(
        json.dumps(_multipolygon_feature("X", "P", "t2-n1")["geometry"]), srid=4326
    )
    for level, node_id, parent in (
        ("t2-n1", "AMAZONAS_1", "AMAZONAS"),
        ("t2-n1_5", "AMAZONAS_1.1", "AMAZONAS_1"),
        ("t2-n2", "AMAZONAS_1.1.1", "AMAZONAS_1.1"),
    ):
        T2Geometry.objects.create(
            level=level,
            node_id=node_id,
            parent_node_id=parent,
            source_node_id=node_id,
            geometry_version="isolation-v1",
            geometry=geometry,
            active=True,
        )
    assert list(T2Geometry.objects.filter(level="t2-n1").values_list("node_id", flat=True)) == ["AMAZONAS_1"]
    assert list(T2Geometry.objects.filter(level="t2-n1_5").values_list("node_id", flat=True)) == ["AMAZONAS_1.1"]
    assert list(T2Geometry.objects.filter(level="t2-n2").values_list("node_id", flat=True)) == ["AMAZONAS_1.1.1"]
