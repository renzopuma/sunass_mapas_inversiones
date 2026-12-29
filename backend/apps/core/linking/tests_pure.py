"""Pruebas unitarias puras (sin Django ni red) para la pista C."""
import unittest
from apps.core.linking.verificador import (
    Candidato,
    Propuesta,
    Veredicto,
    construir_preguntas_noul,
    llamar_api_decisions,
    verificar,
    verificar_todos,
    verificar_candidatos_dos_ordenes,
)


class TestVerificadorJEV(unittest.TestCase):
    def test_verificar_propuesta_vacia(self):
        prop = Propuesta(codigos=[], citas=[], modelo="mock", prompt_version="v1")
        veredicto = verificar(prop)
        self.assertIsInstance(veredicto, Veredicto)
        self.assertEqual(veredicto.codigo, "")
        self.assertFalse(veredicto.aceptado)
        self.assertEqual(veredicto.prob, 0.0)
        self.assertFalse(veredicto.revisar)

    def test_construir_preguntas_noul_y_desambiguacion(self):
        c1 = Candidato(codigo="0101010001", nombre="SANTA ROSA", ubigeo="010101")
        c2 = Candidato(codigo="0101010002", nombre="SANTA ROSA", ubigeo="010101")
        c3 = Candidato(codigo="0101010003", nombre="NUEVO PROGRESO", ubigeo="010101")

        qs, clave = construir_preguntas_noul([c1, c2, c3])
        self.assertIn("n_0101010001", qs)
        self.assertIn("n_0101010002", qs)
        self.assertIn("n_0101010003", qs)

        # Como SANTA ROSA está duplicado, debe tener sufijo con últimos 4 dígitos
        self.assertIn("SANTA ROSA [0001]", qs["n_0101010001"]["instructions"])
        self.assertIn("SANTA ROSA [0002]", qs["n_0101010002"]["instructions"])
        # NUEVO PROGRESO es único
        self.assertIn('"NUEVO PROGRESO"', qs["n_0101010003"]["instructions"])
        self.assertNotIn("[0003]", qs["n_0101010003"]["instructions"])

    def test_dos_ordenes_ambas_aceptan(self):
        cand = Candidato(codigo="1501010001", nombre="CHILCA", ubigeo="150101")
        prop = Propuesta(
            codigos=["1501010001"],
            citas=["Chilca"],
            modelo="gpt-6-luna",
            prompt_version="v1",
            cui="2345678",
            texto="Instalacion de red de agua en Chilca.",
            candidatos=[cand],
        )

        def mock_cliente(texto, preguntas, modelo):
            return {
                "answers": {"n_1501010001": {"noul": 0.88}},
                "usage": {"cost": 0.0001},
            }

        veredicto = verificar(prop, cliente_fn=mock_cliente)
        self.assertEqual(veredicto.codigo, "1501010001")
        self.assertTrue(veredicto.aceptado)
        self.assertFalse(veredicto.revisar)
        self.assertAlmostEqual(veredicto.prob, 0.88, places=2)

    def test_dos_ordenes_ambas_rechazan(self):
        cand = Candidato(codigo="1501010001", nombre="CHILCA", ubigeo="150101")
        prop = Propuesta(
            codigos=["1501010001"],
            citas=["Chilca"],
            modelo="gpt-6-luna",
            prompt_version="v1",
            cui="2345678",
            texto="Obra lejana sin mencion.",
            candidatos=[cand],
        )

        def mock_cliente(texto, preguntas, modelo):
            return {
                "answers": {"n_1501010001": {"noul": 0.15}},
                "usage": {"cost": 0.0001},
            }

        veredicto = verificar(prop, cliente_fn=mock_cliente)
        self.assertEqual(veredicto.codigo, "1501010001")
        self.assertFalse(veredicto.aceptado)
        self.assertFalse(veredicto.revisar)
        self.assertAlmostEqual(veredicto.prob, 0.15, places=2)

    def test_dos_ordenes_discrepan_marca_revisar(self):
        cand = Candidato(codigo="1501010001", nombre="CHILCA", ubigeo="150101")
        prop = Propuesta(
            codigos=["1501010001"],
            citas=["Chilca"],
            modelo="gpt-6-luna",
            prompt_version="v1",
            cui="2345678",
            texto="Texto ambiguo.",
            candidatos=[cand],
        )

        llamadas = []

        def mock_cliente(texto, preguntas, modelo):
            llamadas.append(1)
            # Primera corrida da 0.75, segunda da 0.25 (discrepancia alrededor de 0.5)
            p = 0.75 if len(llamadas) == 1 else 0.25
            return {
                "answers": {"n_1501010001": {"noul": p}},
                "usage": {"cost": 0.0001},
            }

        veredicto = verificar(prop, cliente_fn=mock_cliente)
        self.assertEqual(veredicto.codigo, "1501010001")
        self.assertFalse(veredicto.aceptado)
        self.assertTrue(veredicto.revisar)
        self.assertEqual(veredicto.prob, 0.5)

    def test_verificar_todos_y_costo(self):
        c1 = Candidato(codigo="1501010001", nombre="CHILCA", ubigeo="150101")
        c2 = Candidato(codigo="1501010002", nombre="SALINAS", ubigeo="150101")
        prop = Propuesta(
            codigos=["1501010001", "1501010002"],
            citas=["Chilca", "Salinas"],
            modelo="gpt-6-luna",
            prompt_version="v1",
            cui="2345678",
            texto="Obras en Chilca y Salinas.",
            candidatos=[c1, c2],
        )

        def mock_cliente(texto, preguntas, modelo):
            return {
                "answers": {
                    "n_1501010001": {"noul": 0.9},
                    "n_1501010002": {"noul": 0.3},
                },
                "usage": {"cost": 0.0002},
            }

        veredictos, costo = verificar_todos(prop, cliente_fn=mock_cliente)
        self.assertEqual(len(veredictos), 2)
        v1, v2 = veredictos
        self.assertEqual(v1.codigo, "1501010001")
        self.assertTrue(v1.aceptado)
        self.assertFalse(v1.revisar)

        self.assertEqual(v2.codigo, "1501010002")
        self.assertFalse(v2.aceptado)
        self.assertFalse(v2.revisar)

        # 2 corridas * 0.0002 = 0.0004
        self.assertAlmostEqual(costo, 0.0004, places=4)

    def test_sin_api_key_lanza_error_sin_cliente_fn(self):
        import os
        old_key = os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            with self.assertRaises(RuntimeError):
                llamar_api_decisions("texto", {"q1": {}})
        finally:
            if old_key is not None:
                os.environ["OPENROUTER_API_KEY"] = old_key


from apps.core.linking.orquestador import (
    Resultado,
    formatear_reporte,
    orquestar_lote,
    procesar_cui,
)


class TestOrquestadorCascada(unittest.TestCase):
    def test_reglas_exacto_1_ccpp_acepta_nivel_a(self):
        def mock_cands(cui):
            return [Candidato(codigo="1501010001", nombre="CHILCA", ubigeo="150101")]

        def mock_reglas(cui):
            return Resultado(codigos=["1501010001"], nivel="A", evidencia="Regla nombre exacto")

        proponer_llamado = False

        def mock_proponer(cui, texto, cands):
            nonlocal proponer_llamado
            proponer_llamado = True
            return Propuesta(codigos=[], citas=[], modelo="m", prompt_version="v")

        links, costo = procesar_cui(
            cui="1001",
            texto="Obra Chilca",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
        )

        self.assertFalse(proponer_llamado)
        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link.cui, "1001")
        self.assertEqual(link.ccpp_codigo, "1501010001")
        self.assertEqual(link.nivel, "A")
        self.assertEqual(link.metodo, "reglas")
        self.assertFalse(link.revisar)
        self.assertIsNone(link.jev_prob)
        self.assertEqual(costo, 0.0)

    def test_reglas_0_deriva_a_llm_y_jev_confirma_nivel_b(self):
        def mock_cands(cui):
            return [Candidato(codigo="1501010002", nombre="SALINAS", ubigeo="150101")]

        def mock_reglas(cui):
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(
                codigos=["1501010002"],
                citas=["Salinas"],
                modelo="gpt-6-luna",
                prompt_version="v1",
            )

        def mock_verificar(prop):
            return Veredicto(codigo="1501010002", prob=0.92, aceptado=True, revisar=False)

        links, _ = procesar_cui(
            cui="1002",
            texto="Obra en Salinas",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
            verificar_fn=mock_verificar,
        )

        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link.ccpp_codigo, "1501010002")
        self.assertEqual(link.nivel, "B")
        self.assertEqual(link.metodo, "llm+jev")
        self.assertFalse(link.revisar)
        self.assertEqual(link.jev_prob, 0.92)

    def test_jev_discrepancia_marca_nivel_c_y_revisar(self):
        def mock_cands(cui):
            return [Candidato(codigo="1501010003", nombre="DUDOSO", ubigeo="150101")]

        def mock_reglas(cui):
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(
                codigos=["1501010003"],
                citas=["Dudoso"],
                modelo="gpt-6-luna",
                prompt_version="v1",
            )

        def mock_verificar(prop):
            return Veredicto(codigo="1501010003", prob=0.51, aceptado=False, revisar=True)

        links, _ = procesar_cui(
            cui="1003",
            texto="Obra dudosa",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
            verificar_fn=mock_verificar,
        )

        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link.nivel, "C")
        self.assertTrue(link.revisar)

    def test_jev_rechazo_baja_a_nivel_d(self):
        def mock_cands(cui):
            return [Candidato(codigo="1501010004", nombre="LEJANO", ubigeo="150101")]

        def mock_reglas(cui):
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(
                codigos=["1501010004"],
                citas=["Lejano"],
                modelo="gpt-6-luna",
                prompt_version="v1",
            )

        def mock_verificar(prop):
            return Veredicto(codigo="1501010004", prob=0.10, aceptado=False, revisar=False)

        links, _ = procesar_cui(
            cui="1004",
            texto="Obra sin relacion",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
            verificar_fn=mock_verificar,
        )

        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link.nivel, "D")
        self.assertFalse(link.revisar)

    def test_orquestar_lote_y_reporte(self):
        lote = [
            {"cui": "2001", "texto": "Caso A reglas"},
            {"cui": "2002", "texto": "Caso B confirmado"},
            {"cui": "2003", "texto": "Caso C discrepante"},
            {"cui": "2004", "texto": "Caso D no verificado"},
        ]

        def mock_cands(cui):
            return [Candidato(codigo=f"CP_{cui}", nombre=f"NOMBRE_{cui}", ubigeo="150101")]

        def mock_reglas(cui):
            if cui == "2001":
                return Resultado(codigos=["CP_2001"], nivel="A", evidencia="Regla")
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(
                codigos=[f"CP_{cui}"],
                citas=[texto],
                modelo="gpt-6-luna",
                prompt_version="v1",
            )

        def mock_verificar(prop):
            cod = prop.codigos[0]
            if cod == "CP_2002":
                return Veredicto(codigo=cod, prob=0.9, aceptado=True, revisar=False)
            elif cod == "CP_2003":
                return Veredicto(codigo=cod, prob=0.5, aceptado=False, revisar=True)
            else:
                return Veredicto(codigo=cod, prob=0.1, aceptado=False, revisar=False)

        links, reporte = orquestar_lote(
            lote_cuis=lote,
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
            verificar_fn=mock_verificar,
        )

        self.assertEqual(len(links), 4)
        self.assertEqual(reporte.total_cuis, 4)
        self.assertEqual(reporte.resueltos_reglas_a, 1)
        self.assertEqual(reporte.verificados_b, 1)
        self.assertEqual(reporte.dudosos_revisar_c, 1)
        self.assertEqual(reporte.no_verificados_d, 1)
        self.assertEqual(reporte.total_revisar, 1)
        self.assertEqual(reporte.pct_revisar, 25.0)

        reporte_str = formatear_reporte(reporte)
        self.assertIn("REPORTE DE VINCULACIÓN CUI-CCPP", reporte_str)
        self.assertIn("Total de CUIs procesados       : 4", reporte_str)
        self.assertIn("Nivel A                      : 1", reporte_str)
        self.assertIn("Nivel B                      : 1", reporte_str)
        self.assertIn("Nivel C                      : 1", reporte_str)
        self.assertIn("Nivel D                      : 1", reporte_str)
        self.assertIn("25.0 %", reporte_str)

    def test_orquestador_propuesta_con_multiples_codigos(self):
        def mock_cands(cui):
            return [
                Candidato(codigo="1501010010", nombre="CCPP_1", ubigeo="150101"),
                Candidato(codigo="1501010020", nombre="CCPP_2", ubigeo="150101"),
            ]

        def mock_reglas(cui):
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(
                codigos=["1501010010", "1501010020"],
                citas=["Cita 1", "Cita 2"],
                modelo="gpt-6-luna",
                prompt_version="v1",
            )

        def mock_verificar(prop):
            cod = prop.codigos[0]
            if cod == "1501010010":
                return Veredicto(codigo=cod, prob=0.85, aceptado=True, revisar=False)
            return Veredicto(codigo=cod, prob=0.15, aceptado=False, revisar=False)

        links, _ = procesar_cui(
            cui="3001",
            texto="Obra en CCPP 1 y CCPP 2",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
            verificar_fn=mock_verificar,
        )

        self.assertEqual(len(links), 2)
        l1, l2 = links
        self.assertEqual(l1.ccpp_codigo, "1501010010")
        self.assertEqual(l1.nivel, "B")
        self.assertFalse(l1.revisar)
        self.assertEqual(l2.ccpp_codigo, "1501010020")
        self.assertEqual(l2.nivel, "D")
        self.assertFalse(l2.revisar)

    def test_orquestador_cui_sin_propuestas_retorna_vacio(self):
        def mock_cands(cui):
            return []

        def mock_reglas(cui):
            return Resultado(codigos=[], nivel="D", evidencia="")

        def mock_proponer(cui, texto, cands):
            return Propuesta(codigos=[], citas=[], modelo="m", prompt_version="v")

        links, costo = procesar_cui(
            cui="3002",
            texto="Sin informacion",
            candidatos_fn=mock_cands,
            reglas_fn=mock_reglas,
            proponer_fn=mock_proponer,
        )

        self.assertEqual(links, [])
        self.assertEqual(costo, 0.0)


if __name__ == "__main__":
    unittest.main()


