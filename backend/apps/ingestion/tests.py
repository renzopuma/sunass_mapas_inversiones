from django.contrib.gis.geos import Point
from django.test import TestCase

from apps.core.models import CentroPoblado, InvestmentChange
from apps.ingestion.mef import FetchResult, persist_snapshot


class MefPersistenceTests(TestCase):
    def setUp(self):
        self.cp = CentroPoblado.objects.create(
            codigo_inei="000001",
            nombre="Centro de prueba",
            tipo="RURAL",
            geometry=Point(-70.0, -15.0, srid=4326),
        )

    def snapshot(self, name="Proyecto de prueba"):
        record = {
            "CODIGO_UNICO": "12345",
            "NOMBRE_INVERSION": name,
            "FUNCION": "SANEAMIENTO",
            "DEPARTAMENTO": "PUNO",
            "LATITUD": "-15.0",
            "LONGITUD": "-70.0",
            "COSTO_ACTUALIZADO": "1000.50",
        }
        return FetchResult(
            records=[record], pages=1, records_received=1, records_without_cui=0,
            duplicates_removed=0, api_total=1,
        )

    def test_snapshot_is_idempotent_and_records_history(self):
        first = persist_snapshot(self.snapshot(), filters={})
        second = persist_snapshot(self.snapshot(), filters={})

        self.assertEqual(first.inserted, 1)
        self.assertEqual(second.unchanged, 1)
        self.assertEqual(second.updated, 0)
        self.assertEqual(InvestmentChange.objects.filter(change_type="inserted").count(), 1)
        self.assertEqual(InvestmentChange.objects.filter(change_type="updated").count(), 0)

    def test_changed_payload_is_audited(self):
        persist_snapshot(self.snapshot(), filters={})
        run = persist_snapshot(self.snapshot("Proyecto actualizado"), filters={})

        self.assertEqual(run.updated, 1)
        self.assertEqual(InvestmentChange.objects.filter(change_type="updated").count(), 1)

