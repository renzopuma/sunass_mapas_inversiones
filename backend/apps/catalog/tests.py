from django.core.management import call_command
from django.test import TestCase
from django.test.utils import override_settings
from tempfile import NamedTemporaryFile

from apps.catalog.models import IndicatorValue
from apps.core.models import CentroPoblado


class EnvironmentalIndicatorLoadTests(TestCase):
    def setUp(self):
        CentroPoblado.objects.create(codigo_inei="010101001", nombre="CP ambiental")

    def test_loads_environmental_series_and_exposes_metadata(self):
        with NamedTemporaryFile("w", suffix=".csv") as handle:
            handle.write("codigo_inei,date,indicator_code,mean_value,sample_count,quality_flag\n")
            handle.write("010101001,2026-01-01,precipitation_monthly_mm,112.5,4,VALID\n")
            handle.flush()
            call_command("load_environmental_indicators", file=handle.name, source="GPM IMERG",
                         product="IMERG Final", source_version="07", storage_uri="s3://water-monitor/imerg/2026-01.csv")
        value = IndicatorValue.objects.select_related("indicator_type", "source").get()
        self.assertEqual(value.indicator_type.code, "precipitation_monthly_mm")
        self.assertEqual(value.indicator_type.unit, "mm")
        self.assertEqual(value.mean_value, 112.5)
        self.assertEqual(value.source.name, "GPM IMERG")
