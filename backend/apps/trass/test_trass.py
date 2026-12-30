"""Pruebas unitarias para reglas puras, guardia Oracle solo lectura y loader streaming MEF."""

from __future__ import annotations

import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from apps.trass.mef_gasto_loader import (
    discover_mef_gasto_files,
    stream_aggregate_mef_saneamiento,
)
from apps.trass.oracle_client import (
    SQL_GSF_MC_DETALLE,
    SQL_SUP_POS_DET_AGG,
    SQL_TRM_RESOLUCIONES_WITH_MOT_FAL,
    assert_read_only_sql,
)
from apps.trass.rules import (
    FUENTE_POBLACION_CENSO_2017,
    ExpedienteReincidenciaInput,
    analyze_suministro_reincidencia,
    classify_fallo,
    classify_materia_prop6,
    classify_mef_quadrant,
    classify_reincidencia,
    compute_irt_and_brecha,
    compute_scorecard_compuesto,
    compute_z_score,
    iso_week_label,
    normalize_grupo_matriz,
    quartile_thresholds,
)


class TrassRulesTests(TestCase):
    def test_normalize_grupo_matriz_consolidates_sedapal(self):
        self.assertEqual(normalize_grupo_matriz("EQUIPO COMERCIAL SJL"), "SEDAPAL")
        self.assertEqual(normalize_grupo_matriz("Equipo Comercial Callao"), "SEDAPAL")
        self.assertEqual(normalize_grupo_matriz("EPS EMAPICA S.A."), "EPS EMAPICA S.A.")

    def test_classify_fallo(self):
        self.assertEqual(classify_fallo("FUNDADO"), (True, False, True))
        self.assertEqual(classify_fallo("FUNDADO EN PARTE"), (True, False, True))
        self.assertEqual(classify_fallo("NULO"), (True, True, False))
        self.assertEqual(classify_fallo("INFUNDADO"), (False, False, False))
        self.assertEqual(classify_fallo("IMPROCEDENTE"), (False, False, False))

    def test_classify_materia_prop6(self):
        self.assertEqual(classify_materia_prop6("FALTA DE AGUA"), "OPERACIONAL")
        self.assertEqual(classify_materia_prop6("BAJA PRESIÓN"), "OPERACIONAL")
        self.assertEqual(classify_materia_prop6("RECLAMO OPERATIVO"), "OPERACIONAL")
        self.assertEqual(classify_materia_prop6("CONSUMO MEDIDO"), "COMERCIAL")
        self.assertEqual(classify_materia_prop6("CONCEPTOS EMITIDOS"), "COMERCIAL")
        self.assertEqual(classify_materia_prop6("CORTE INDEBIDO"), "COMERCIAL")
        self.assertEqual(classify_materia_prop6("OTRO TRAMITE"), "OTROS")
        self.assertEqual(FUENTE_POBLACION_CENSO_2017["anio_referencia"], 2017)

    def test_compute_z_score_alert(self):
        mean, std, z, alert = compute_z_score(25.0, [5, 6, 4, 5, 5, 6, 4, 5, 5, 6, 4, 5])
        self.assertAlmostEqual(mean, 5.0, places=2)
        self.assertGreater(std, 0.0)
        self.assertIsNotNone(z)
        self.assertGreater(z, 2.0)
        self.assertTrue(alert)

    def test_iso_week_label(self):
        label, monday = iso_week_label(date(2026, 12, 30))
        self.assertTrue(label.startswith("2026-W"))
        self.assertEqual(monday.weekday(), 0)

    def test_reincidencia_analysis(self):
        self.assertEqual(classify_reincidencia(3, 12), "CRONICO")
        self.assertEqual(classify_reincidencia(2, 12), "LEVE")
        self.assertEqual(classify_reincidencia(3, 24), "LEVE")
        self.assertEqual(classify_reincidencia(4, 24), "CRONICO")

        items = [
            ExpedienteReincidenciaInput(
                ide_exp=1,
                fec_ing=datetime(2026, 1, 10, tzinfo=timezone.utc),
                materia_key="01",
                es_duplicado=False,
                es_fundado_resuelto=True,
                fec_res=date(2026, 2, 1),
                periodos_prd=frozenset({"202512"}),
            ),
            ExpedienteReincidenciaInput(
                ide_exp=2,
                fec_ing=datetime(2026, 3, 1, tzinfo=timezone.utc),
                materia_key="01",
                es_duplicado=True,
                es_fundado_resuelto=False,
                fec_res=None,
                periodos_prd=frozenset({"202512"}),
            ),
        ]
        res = analyze_suministro_reincidencia(items)
        self.assertTrue(res["reincidencia_post_fundado"])
        self.assertTrue(res["tiene_duplicados"])
        self.assertTrue(res["posible_acumulable"])
        self.assertEqual(res["n_fundados_previos"], 1)

    def test_scorecard_and_irt(self):
        self.assertEqual(compute_scorecard_compuesto(0.0, 0.0, 100.0), 100.0)
        self.assertEqual(compute_scorecard_compuesto(100.0, 100.0, 0.0), 0.0)
        rows = compute_irt_and_brecha([
            {"id": 1, "volumen": 7500, "tasa_reversion_pct": 95.0, "tasa_reincidencia_pct": 25.0, "acciones_gsf": 70},
            {"id": 2, "volumen": 7200, "tasa_reversion_pct": 64.0, "tasa_reincidencia_pct": 15.0, "acciones_gsf": 340},
            {"id": 3, "volumen": 1000, "tasa_reversion_pct": 30.0, "tasa_reincidencia_pct": 5.0, "acciones_gsf": 100},
        ])
        emapica = next(r for r in rows if r["id"] == 1)
        self.assertGreater(emapica["brecha_regulatoria"], 0)
        self.assertEqual(emapica["es_punto_ciego"], 1.0)

    def test_mef_quadrants(self):
        q25, q50, q75 = quartile_thresholds([10, 20, 30, 40])
        self.assertLessEqual(q25, q50)
        self.assertLessEqual(q50, q75)
        self.assertEqual(classify_mef_quadrant(5.0, 50.0, 40.0, 10.0, 30.0), "ZONA_DESATENDIDA")
        self.assertEqual(classify_mef_quadrant(50.0, 50.0, 40.0, 10.0, 30.0), "INVERSION_INEFICAZ")
        self.assertEqual(classify_mef_quadrant(50.0, 5.0, 40.0, 10.0, 30.0), "ATENDIDA_ESTABLE")


class OracleGuardTests(TestCase):
    def test_allows_select_and_with(self):
        self.assertTrue(assert_read_only_sql("SELECT 1 FROM DUAL").startswith("SELECT"))
        self.assertTrue(assert_read_only_sql("/* c */ WITH x AS (SELECT 1 FROM DUAL) SELECT * FROM x").startswith("WITH"))
        self.assertTrue(assert_read_only_sql(SQL_TRM_RESOLUCIONES_WITH_MOT_FAL).startswith("WITH"))
        self.assertTrue(assert_read_only_sql(SQL_GSF_MC_DETALLE).startswith("SELECT"))
        self.assertTrue(assert_read_only_sql(SQL_SUP_POS_DET_AGG).startswith("SELECT"))

    def test_blocks_mutations_and_multi_statement(self):
        for bad in (
            "DELETE FROM TRASS.TRM_EXP",
            "UPDATE TRASS.TRM_EXP SET IND_ENT_SAL = '0'",
            "DROP TABLE TRASS.TRM_EXP",
            "SELECT 1 FROM DUAL; DROP TABLE X",
            "BEGIN NULL; END;",
        ):
            with self.assertRaises(ValueError):
                assert_read_only_sql(bad)


class MefStreamingLoaderTests(TestCase):
    def test_discovers_mensual_over_diario(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in (
                "2024-Gasto.csv",
                "2025-Gasto-Mensual.csv",
                "2025-Gasto-Diario.csv",
                "2026-Gasto-Mensual.csv",
                "Gastos_Diccionario.csv",
            ):
                (d / name).write_text("x", encoding="utf-8")
            found = [p.name for p in discover_mef_gasto_files(d)]
            self.assertEqual(
                found,
                ["2024-Gasto.csv", "2025-Gasto-Mensual.csv", "2026-Gasto-Mensual.csv"],
            )

    def test_stream_aggregates_mes0_pia_pim_and_monthly_devengado(self):
        header = (
            '"ANO_EJE","MES_EJE","NIVEL_GOBIERNO","DEPARTAMENTO_EJECUTORA",'
            '"DEPARTAMENTO_EJECUTORA_NOMBRE","PROVINCIA_EJECUTORA","PROVINCIA_EJECUTORA_NOMBRE",'
            '"DISTRITO_EJECUTORA","DISTRITO_EJECUTORA_NOMBRE","TIPO_ACT_PROY",'
            '"PRODUCTO_PROYECTO","FUNCION","FUNCION_NOMBRE","DEPARTAMENTO_META",'
            '"DEPARTAMENTO_META_NOMBRE","MONTO_PIA","MONTO_PIM","MONTO_CERTIFICADO",'
            '"MONTO_DEVENGADO","MONTO_GIRADO"\n'
        )
        rows = (
            '"2026","0","M","11","ICA","01","ICA","01","ICA","2","2500001","18","SANEAMIENTO","11","ICA","1000.00","2000.00","1500.00","0","0"\n'
            '"2026","3","M","11","ICA","01","ICA","01","ICA","2","2500001","18","SANEAMIENTO","11","ICA","0","0","0","750.50","700.00"\n'
            '"2026","4","M","11","ICA","01","ICA","01","ICA","2","2500002","18","SANEAMIENTO","11","ICA","0","0","0","249.50","200.00"\n'
            '"2026","4","M","11","ICA","01","ICA","01","ICA","3","3000001","20","SALUD","11","ICA","999","999","999","999","999"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "2026-Gasto-Mensual.csv"
            p.write_text(header + rows, encoding="utf-8")
            agg, stats = stream_aggregate_mef_saneamiento(p, progress_every=0)
            self.assertEqual(stats["matched_saneamiento"], 3)
            # MES=0 holds PIA/PIM, DEV=0
            b0 = agg[(2026, 0, "110101", "11", "M", "2")]
            self.assertEqual(b0.pia, Decimal("1000.00"))
            self.assertEqual(b0.pim, Decimal("2000.00"))
            self.assertEqual(b0.devengado, Decimal("0.00"))
            # Direct sum of MES 0,3,4 yields exact annual DEVENGADO without multiplying PIA/PIM
            total_pia = sum(v.pia for v in agg.values())
            total_pim = sum(v.pim for v in agg.values())
            total_dev = sum(v.devengado for v in agg.values())
            self.assertEqual(total_pia, Decimal("1000.00"))
            self.assertEqual(total_pim, Decimal("2000.00"))
            self.assertEqual(total_dev, Decimal("1000.00"))
