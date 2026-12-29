from unittest.mock import Mock, patch

from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management import call_command
from django.test import TestCase

from apps.catalog.models import SourceAsset
from apps.core.models import AdministrativeUnit


class LandsatDiscoveryTests(TestCase):
    def setUp(self):
        AdministrativeUnit.objects.create(
            code="01", name="AMAZONAS", level="DEPARTMENT",
            geometry=MultiPolygon(Polygon(((-79, -7), (-77, -7), (-77, -5), (-79, -5), (-79, -7))), srid=4326),
        )

    @patch("apps.ingestion.management.commands.discover_landsat_scenes.requests.post")
    def test_discovers_and_registers_stac_scenes(self, post):
        response = Mock()
        response.json.return_value = {"features": [{
            "id": "LC09_TEST", "geometry": {"type": "Polygon", "coordinates": [[[-79, -7], [-77, -7], [-77, -5], [-79, -7]]]},
            "properties": {"datetime": "2026-01-15T15:00:00Z", "eo:cloud_cover": 12.0},
            "assets": {"red": {"href": "https://example.test/red.tif"}, "nir08": {"href": "https://example.test/nir.tif"}},
        }]}
        post.return_value = response
        call_command("discover_landsat_scenes", department="AMAZONAS", start="2026-01-01", end="2026-01-31")
        asset = SourceAsset.objects.get()
        self.assertEqual(asset.source, "USGS Landsat")
        self.assertEqual(asset.metadata["cloud_cover_pct"], 12.0)
        self.assertEqual(asset.status, "RAW")
