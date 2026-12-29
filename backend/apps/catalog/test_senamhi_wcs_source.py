from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase

from apps.catalog.management.commands.fetch_senamhi_wcs_rainfall import (
    DEFAULT_WCS_URL,
    build_wcs_url,
    inspect_raster,
    register_source_asset,
)
from apps.catalog.models import SourceAsset
from apps.catalog.rainfall_sources import identify_source


class SenamhiWcsSourceTests(SimpleTestCase):
    def test_wcs_url_uses_coverage_id_and_does_not_download(self):
        url = build_wcs_url(
            DEFAULT_WCS_URL,
            "monitoreo_meteorologico:prec_1",
        )
        self.assertIn("service=WCS", url)
        self.assertIn("request=GetCoverage", url)
        self.assertIn("coverageId=monitoreo_meteorologico%3Aprec_1", url)
        self.assertIn("format=image%2Ftiff", url)

        with TemporaryDirectory() as temp, patch(
            "apps.catalog.management.commands.fetch_senamhi_wcs_rainfall.urllib.request.urlopen"
        ) as urlopen:
            call_command(
                "fetch_senamhi_wcs_rainfall",
                observed_date="2026-11-08",
                coverage_id="monitoreo_meteorologico:prec_1",
                output=Path(temp) / "prec_2026-11-08.tif",
                dry_run=True,
            )
            urlopen.assert_not_called()

    def test_source_families_are_explicit_and_distinct(self):
        self.assertEqual(identify_source("SENAMHI-WCS-monitoreo-precipitacion").family, "senamhi_wcs")
        self.assertEqual(identify_source("GPM-IMERG-Late-v07B").family, "imerg")
        self.assertEqual(identify_source("PISCO-SENAMHI diario").family, "pisco")
        self.assertEqual(identify_source("PISCOp-v3.0").family, "pisco")

    def test_wcs_raster_metadata_requires_epsg4326_and_keeps_bbox(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin

        with TemporaryDirectory() as temp:
            path = Path(temp) / "prec.tif"
            with rasterio.open(
                path,
                "w",
                driver="GTiff",
                width=2,
                height=2,
                count=1,
                dtype="float32",
                crs="EPSG:4326",
                transform=from_origin(-81.4, 2, 0.1, 0.1),
                nodata=-9999,
            ) as dataset:
                dataset.write(np.ones((2, 2), dtype="float32"), 1)
            metadata = inspect_raster(path)
        self.assertEqual(metadata["crs"], "EPSG:4326")
        self.assertEqual(metadata["bbox"], [-81.4, 1.8, -81.2, 2.0])


@skipUnless(connection.vendor == "postgresql", "El registro de SourceAsset requiere PostGIS.")
class SenamhiWcsSourceAssetTests(TestCase):
    def test_registers_auditable_wcs_asset_without_t2_rows(self):
        from datetime import date

        raster = {
            "crs": "EPSG:4326",
            "bbox": [-81.4, 1.8, -81.2, 2.0],
            "width": 2,
            "height": 2,
            "count": 1,
            "dtype": "float32",
            "nodata": -9999.0,
            "resolution": {"x_degrees": 0.1, "y_degrees": 0.1},
            "transform": [0.1, 0.0, -81.4, 0.0, -0.1, 2.0, 0.0, 0.0, 1.0],
        }
        with TemporaryDirectory() as temp:
            output = Path(temp) / "prec_2026-11-08.tif"
            output.write_bytes(b"synthetic raster placeholder")
            asset = register_source_asset(
                output=output,
                observed_date=date(2026, 11, 8),
                product="SENAMHI-WCS-monitoreo-precipitacion",
                product_version="monitoreo_meteorologico-WCS",
                coverage_id="monitoreo_meteorologico:prec_1",
                source_url=build_wcs_url(
                    DEFAULT_WCS_URL,
                    "monitoreo_meteorologico:prec_1",
                ),
                raster=raster,
                checksum="a" * 64,
            )

        self.assertEqual(asset.source, "SENAMHI_IDESEP_WCS")
        self.assertEqual(asset.acquisition_date.isoformat(), "2026-11-08")
        self.assertEqual(asset.crs, "EPSG:4326")
        self.assertEqual(asset.checksum, "sha256:" + "a" * 64)
        self.assertEqual(asset.license, "PENDING_CONFIRMATION")
        self.assertEqual(asset.metadata["coverage_id"], "monitoreo_meteorologico:prec_1")
        self.assertEqual(asset.metadata["license_status"], "pending_confirmation")
        self.assertEqual(SourceAsset.objects.count(), 1)
