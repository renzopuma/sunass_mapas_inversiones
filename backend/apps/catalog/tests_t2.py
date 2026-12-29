import json
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase

from apps.catalog.models import T2Geometry, TerritorialRainfallDaily
from apps.catalog.t2 import iter_t2_features


def _feature(node_id, geometry, *, parent=None):
    properties = {"id_nodo": node_id, "nivel": "N1" if parent is None else "N1.5"}
    if parent:
        properties["padre"] = parent
    return {"type": "Feature", "id": node_id, "properties": properties, "geometry": geometry}


def _write_fixture(directory: Path, *, bad_parent=False):
    polygon = {
        "type": "Polygon",
        "coordinates": [[[-79, -7], [-78, -7], [-78, -6], [-79, -7]]],
    }
    multipolygon = {
        "type": "MultiPolygon",
        "coordinates": [[[[-79, -7], [-78, -7], [-78, -6], [-79, -7]]]],
    }
    n1 = directory / "n1.geojson"
    n15 = directory / "n1_5.geojson"
    n2 = directory / "n2.geojson"
    n1.write_text(json.dumps({"type": "FeatureCollection", "features": [_feature("TEST_1", polygon)]}))
    n15.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [_feature("TEST_1.1", multipolygon, parent="MISSING" if bad_parent else "TEST_1")],
            }
        )
    )
    n2.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [_feature("TEST_1.1.1", multipolygon, parent="TEST_1.1")],
            }
        )
    )
    return n1, n15, n2


class T2ModelContractTests(SimpleTestCase):
    def test_models_have_separate_versioned_contracts(self):
        self.assertEqual(T2Geometry._meta.get_field("geometry").srid, 4326)
        self.assertEqual(T2Geometry._meta.get_field("geometry").geom_type, "MULTIPOLYGON")
        self.assertEqual(T2Geometry._meta.get_field("level").choices[0][0], "t2-n1")
        self.assertEqual(TerritorialRainfallDaily._meta.get_field("value_mm").null, True)
        self.assertEqual(TerritorialRainfallDaily._meta.get_field("anomaly_pct").null, True)
        self.assertEqual(TerritorialRainfallDaily._meta.get_field("mixed_product").default, False)
        self.assertEqual(TerritorialRainfallDaily._meta.get_field("observed_date").null, False)
        names = {constraint.name for constraint in TerritorialRainfallDaily._meta.constraints}
        self.assertIn("unique_t2_rainfall_daily", names)
        self.assertIn("t2_rainfall_missing_reason_required", names)

    def test_importer_normalizes_polygon_and_preserves_multipolygon_and_parent(self):
        with TemporaryDirectory() as temp:
            n1, n15, _ = _write_fixture(Path(temp))
            first = list(iter_t2_features(n1, level="t2-n1"))[0]
            second = list(iter_t2_features(n15, level="t2-n1_5"))[0]
        self.assertIsInstance(first["geometry"], MultiPolygon)
        self.assertIsInstance(second["geometry"], MultiPolygon)
        self.assertEqual(second["parent_node_id"], "TEST_1")
        self.assertTrue(second["metadata"]["properties_preserved"])

    def test_importer_rejects_declared_3857_instead_of_relabeling(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "wrong-crs.geojson"
            path.write_text(
                json.dumps(
                    {
                        "type": "FeatureCollection",
                        "crs": {"type": "name", "properties": {"name": "EPSG:3857"}},
                        "features": [_feature("TEST_1", {"type": "Polygon", "coordinates": []})],
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, "EPSG:3857"):
                list(iter_t2_features(path, level="t2-n1"))

    def test_importer_dry_run_rejects_parent_outside_batch(self):
        with TemporaryDirectory() as temp:
            n1, n15, n2 = _write_fixture(Path(temp), bad_parent=True)
            with self.assertRaisesRegex(CommandError, "Padre N1 inexistente"):
                call_command(
                    "import_t2_geojson",
                    n1_file=n1,
                    n1_5_file=n15,
                    n2_file=n2,
                    geometry_version="test-v1",
                    allow_count_mismatch=True,
                    dry_run=True,
                )

    def test_importer_does_not_apply_650_count_to_optional_n2(self):
        with TemporaryDirectory() as temp:
            n1, n15, n2 = _write_fixture(Path(temp))
            call_command(
                "import_t2_geojson",
                n1_file=n1,
                n1_5_file=n15,
                n2_file=n2,
                geometry_version="test-v1",
                expected_n1=1,
                expected_n1_5=1,
                dry_run=True,
            )


@skipUnless(connection.vendor == "postgresql", "T2 PostGIS integration test requires PostgreSQL/PostGIS")
class T2PostGISIntegrationTests(TestCase):
    def test_import_is_idempotent_and_replace_versions_safely(self):
        with TemporaryDirectory() as temp:
            n1, n15, n2 = _write_fixture(Path(temp))
            kwargs = {
                "n1_file": n1,
                "n1_5_file": n15,
                "n2_file": n2,
                "allow_count_mismatch": True,
            }
            call_command("import_t2_geojson", geometry_version="test-v1", **kwargs)
            call_command("import_t2_geojson", geometry_version="test-v1", **kwargs)
            self.assertEqual(T2Geometry.objects.count(), 3)
            self.assertEqual(T2Geometry.objects.filter(active=True).count(), 3)
            call_command("import_t2_geojson", geometry_version="test-v2", replace=True, **kwargs)
            self.assertEqual(T2Geometry.objects.count(), 6)
            self.assertEqual(T2Geometry.objects.filter(geometry_version="test-v2", active=True).count(), 3)
            self.assertEqual(T2Geometry.objects.filter(geometry_version="test-v1", active=True).count(), 0)

    def test_rainfall_zero_and_missing_are_distinct_and_idempotent_key_is_separate(self):
        common = {
            "level": "t2-n1",
            "node_id": "TEST_1",
            "parent_node_id": None,
            "observed_date": date(2026, 1, 1),
            "index_code": "rainfall",
            "product": "PISCO-SENAMHI",
            "product_version": "v1",
            "aggregation_scope": "T2_GEOMETRY",
            "formula_version": "rain-v1",
            "geometry_version": "test-v1",
            "quality": "VALID",
        }
        TerritorialRainfallDaily.objects.create(**common, value_mm=0.0)
        TerritorialRainfallDaily.objects.create(
            **{**common, "node_id": "TEST_1.1"}, value_mm=None, missing_reason="SIN_DATO"
        )
        self.assertEqual(TerritorialRainfallDaily.objects.get(node_id="TEST_1").value_mm, 0.0)
        self.assertIsNone(TerritorialRainfallDaily.objects.get(node_id="TEST_1.1").value_mm)
