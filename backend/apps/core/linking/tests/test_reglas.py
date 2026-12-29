import unittest
from apps.core.linking.reglas import (
    candidatos,
    hibrido,
    limpiar_fuente_datos,
    preseleccionar,
    reglas,
    reglas_estrictas,
    similitud_en_texto,
)
from apps.core.linking.tipos import Candidato, Resultado


class TestReglas(unittest.TestCase):
    def setUp(self):
        limpiar_fuente_datos()

    def test_descarte_contexto_admin(self):
        cands = [
            Candidato(codigo="0101010001", nombre="CHACHAPOYAS", ubigeo="010101"),
        ]
        # Precedido por DISTRITO DE debe descartarse en estricto
        txt_admin = "MEJORAMIENTO EN EL DISTRITO DE CHACHAPOYAS"
        res_estricto = reglas(txt_admin, cands, estricto=True)
        res_simple = reglas(txt_admin, cands, estricto=False)
        self.assertEqual(res_estricto, [])
        self.assertEqual(res_simple, ["0101010001"])

        # No precedido por admin debe mantenerse
        txt_ok = "MEJORAMIENTO EN LA LOCALIDAD DE CHACHAPOYAS"
        self.assertEqual(reglas(txt_ok, cands, estricto=True), ["0101010001"])

    def test_descarte_subcadena_mas_larga(self):
        cands = [
            Candidato(codigo="001", nombre="SAN JUAN", ubigeo="010101"),
            Candidato(codigo="002", nombre="SAN JUAN BAUTISTA", ubigeo="010101"),
        ]
        txt = "OBRA EN LA COMUNIDAD DE SAN JUAN BAUTISTA"
        res_estricto = reglas(txt, cands, estricto=True)
        # SAN JUAN debe descartarse porque SAN JUAN BAUTISTA es más larga y lo contiene
        self.assertEqual(res_estricto, ["002"])
        # En simple aparecen ambos
        res_simple = reglas(txt, cands, estricto=False)
        self.assertEqual(sorted(res_simple), ["001", "002"])

    def test_longitud_minima_nombre(self):
        cands = [
            Candidato(codigo="001", nombre="SOL", ubigeo="010101"),  # < 4 letras
            Candidato(codigo="002", nombre="LIMA", ubigeo="010101"),  # >= 4 letras
        ]
        txt = "OBRA EN SOL Y EN LIMA"
        self.assertEqual(reglas(txt, cands, estricto=True), ["002"])

    def test_reglas_estrictas_contrato(self):
        cands = [
            Candidato(codigo="001", nombre="PUERTO NUEVO", ubigeo="010101"),
            Candidato(codigo="002", nombre="BELLA VISTA", ubigeo="010101"),
        ]
        # Caso 1 match -> nivel A
        res1 = reglas_estrictas("test1", texto="OBRA EN PUERTO NUEVO", candidatos_lista=cands)
        self.assertIsInstance(res1, Resultado)
        self.assertEqual(res1.codigos, ["001"])
        self.assertEqual(res1.nivel, "A")
        self.assertIn("coincidencia única", res1.evidencia)

        # Caso 2 matches -> nivel B
        res2 = reglas_estrictas("test2", texto="OBRA EN PUERTO NUEVO Y BELLA VISTA", candidatos_lista=cands)
        self.assertEqual(res2.codigos, ["001", "002"])
        self.assertEqual(res2.nivel, "B")

        # Caso 0 matches -> nivel ""
        res0 = reglas_estrictas("test0", texto="OBRA SIN CCPP NOMBRADO", candidatos_lista=cands)
        self.assertEqual(res0.codigos, [])
        self.assertEqual(res0.nivel, "")

    def test_preseleccionar(self):
        cands = [
            Candidato(codigo=str(i), nombre=f"LOCALIDAD {i}", ubigeo="010101", poblacion=i * 10)
            for i in range(200)
        ]
        txt = "PROYECTO EN LOCALIDAD 50"
        presel, hubo_corte = preseleccionar(txt, cands, k=60)
        self.assertTrue(hubo_corte)
        self.assertEqual(len(presel), 60)
        # La localidad que hace match exacto debe estar primera o priorizada
        cods = [c.codigo for c in presel]
        self.assertIn("50", cods[:5])

    def test_similitud_e_hibrido(self):
        txt = "REPARACION EN CASERIO LAS KINEAS"
        cands = [
            Candidato(codigo="001", nombre="LAS QUINEAS", ubigeo="010101"),
        ]
        sim = similitud_en_texto(txt, "LAS QUINEAS")
        self.assertGreaterEqual(sim, 0.80)

        # hibrido acepta la propuesta del LLM si pasa umbral de similitud
        hib = hibrido(txt, cands, mencionados_llm=["001"], estricto_codes=[], umbral=0.80)
        self.assertEqual(hib, ["001"])


if __name__ == "__main__":
    unittest.main()
