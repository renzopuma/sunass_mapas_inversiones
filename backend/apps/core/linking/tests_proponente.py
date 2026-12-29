import unittest
import os
import json
import io
import urllib.error
import tempfile
import shutil
from apps.core.linking.proponente import (
    Candidato,
    Propuesta,
    proponer,
    MODELO_PRIMARIO,
    MODELO_RESPALDO,
    PROMPT_VERSION,
    ApiKeyMissingError,
    TopeGastoAlcanzadoError,
    OpenRouterError,
)


class FakeHTTPResponse:
    def __init__(self, data_dict):
        self._data = json.dumps(data_dict).encode("utf-8")

    def read(self):
        return self._data


class MockOpener:
    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def open(self, req, timeout=120):
        self.requests.append(req)
        return self.handler(req)


class TestProponenteEsqueleto(unittest.TestCase):

    def test_contrato_inicial(self):
        candidatos = [
            Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901"),
        ]
        def handler(req):
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({"choices": [{"message": {"content": content}}]})

        propuesta = proponer(
            "12345",
            "Obra en Churin",
            candidatos,
            api_key="sk-fake",
            opener=MockOpener(handler),
        )
        self.assertIsInstance(propuesta, Propuesta)
        self.assertEqual(propuesta.modelo, MODELO_PRIMARIO)
        self.assertEqual(propuesta.prompt_version, PROMPT_VERSION)
        self.assertEqual(propuesta.codigos, ["0001"])
        self.assertEqual(propuesta.citas, "Churin")
        self.assertIsInstance(propuesta.codigos, list)
        self.assertIsInstance(propuesta.citas, str)



class TestValidacion(unittest.TestCase):
    def test_norm(self):
        from apps.core.linking.proponente import norm
        self.assertEqual(norm("Churín (Oyón)"), "CHURIN OYON")
        self.assertEqual(norm("  San   José  "), "SAN JOSE")
        self.assertEqual(norm("ÁÉÍÓÚ ñ"), "AEIOU N")

    def test_validar_respuesta_valida(self):
        from apps.core.linking.proponente import validar_respuesta
        texto = "Mejoramiento del sistema de agua potable en la localidad de Churin, distrito de Pachangara."
        candidatos = {"0001", "0002"}
        content = '{"mencionados": ["0001"], "nivel": "A", "evidencia": "localidad de Churin", "tipo_obra": "agua potable", "ambito": "rural"}'
        res = validar_respuesta(texto, candidatos, content)
        self.assertTrue(res["json_ok"])
        self.assertEqual(res["mencionados"], ["0001"])
        self.assertEqual(res["nivel"], "A")
        self.assertFalse(res["cita_invalida"])
        self.assertFalse(res["descartado"])
        self.assertEqual(res["codigos_alucinados"], 0)

    def test_validar_codigo_alucinado(self):
        from apps.core.linking.proponente import validar_respuesta
        texto = "Mejoramiento en la localidad de Churin."
        candidatos = {"0001"}
        content = '{"mencionados": ["0001", "9999"], "nivel": "B", "evidencia": "localidad de Churin", "tipo_obra": "agua potable", "ambito": "rural"}'
        res = validar_respuesta(texto, candidatos, content)
        self.assertTrue(res["json_ok"])
        self.assertEqual(res["mencionados"], ["0001"])
        self.assertEqual(res["codigos_alucinados"], 1)

    def test_validar_cita_invalida_descarta(self):
        from apps.core.linking.proponente import validar_respuesta
        texto = "Mejoramiento del sistema en Churin."
        candidatos = {"0001"}
        # Cita inventada que no aparece en el texto
        content = '{"mencionados": ["0001"], "nivel": "A", "evidencia": "localidad de Huacho", "tipo_obra": "agua potable", "ambito": "rural"}'
        res = validar_respuesta(texto, candidatos, content)
        self.assertTrue(res["json_ok"])
        self.assertTrue(res["cita_invalida"])
        self.assertTrue(res["descartado"])
        self.assertEqual(res["mencionados"], [])  # Descartado

    def test_validar_json_invalido(self):
        from apps.core.linking.proponente import validar_respuesta
        texto = "Mejoramiento en Churin."
        candidatos = {"0001"}
        res = validar_respuesta(texto, candidatos, "Esto no es un JSON")
        self.assertFalse(res["json_ok"])
        self.assertTrue(res["descartado"])
        self.assertEqual(res["mencionados"], [])


import tempfile
import shutil


class TestCacheGastoManager(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.cache_file = os.path.join(self.test_dir, "cache_test.jsonl")

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_guardar_y_cargar_cache(self):
        from apps.core.linking.proponente import CacheGastoManager
        manager = CacheGastoManager(cache_path=self.cache_file, tope_usd=1.0)
        entrada = {"content": '{"mencionados": ["01"]}', "usd": 0.05, "pt": 100, "ct": 50}
        manager.guardar("clave_1", entrada)
        self.assertAlmostEqual(manager.gasto_usd, 0.05)

        # Cargar de nuevo desde disco
        manager2 = CacheGastoManager(cache_path=self.cache_file, tope_usd=1.0)
        self.assertAlmostEqual(manager2.gasto_usd, 0.05)
        obt = manager2.obtener("clave_1")
        self.assertIsNotNone(obt)
        self.assertEqual(obt["usd"], 0.05)

    def test_tope_duro_excedido(self):
        from apps.core.linking.proponente import CacheGastoManager, TopeGastoAlcanzadoError
        manager = CacheGastoManager(cache_path=self.cache_file, tope_usd=0.10)
        manager.guardar("k1", {"usd": 0.08})
        # Aún no supera el tope
        manager.verificar_tope()

        manager.guardar("k2", {"usd": 0.03})
        # 0.08 + 0.03 = 0.11 > 0.10
        with self.assertRaises(TopeGastoAlcanzadoError):
            manager.verificar_tope()

class TestProponenteSimulado(unittest.TestCase):

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.cache_file = os.path.join(self.test_dir, "cache_run.jsonl")
        self.sleep_calls = []

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def fake_sleep(self, seconds):
        self.sleep_calls.append(seconds)

    def test_candidatos_vacio_retorna_propuesta_vacia_sin_red(self):
        # Sin API key y sin red, si no hay candidatos retorna vacío
        p = proponer(cui="111", texto="Obra en Pachangara", candidatos=[])
        self.assertEqual(p.codigos, [])
        self.assertEqual(p.citas, "")
        self.assertEqual(p.modelo, MODELO_PRIMARIO)

    def test_falta_api_key_lanza_excepcion(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        # Asegurar que no hay variable de entorno
        old_env = os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            with self.assertRaises(ApiKeyMissingError):
                proponer(
                    cui="111",
                    texto="Obra en Churin",
                    candidatos=cands,
                    cache_path=self.cache_file,
                )
        finally:
            if old_env is not None:
                os.environ["OPENROUTER_API_KEY"] = old_env

    def test_exito_modelo_primario_gpt6_luna(self):
        cands = [
            Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901"),
            Candidato(codigo="0002", nombre="HUANCAHUASI", ubigeo="150901"),
        ]
        texto = "Mejoramiento del servicio en la localidad de Churin distrito de Pachangara."

        def handler(req):
            data = json.loads(req.data.decode("utf-8"))
            self.assertEqual(data["model"], MODELO_PRIMARIO)
            self.assertEqual(data["temperature"], 0)
            self.assertIn("response_format", data)
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "localidad de Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.00015, "prompt_tokens": 1200, "completion_tokens": 80},
                "provider": "OpenAI",
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="100",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )

        self.assertEqual(prop.codigos, ["0001"])
        self.assertEqual(prop.citas, "localidad de Churin")
        self.assertEqual(prop.modelo, MODELO_PRIMARIO)
        self.assertEqual(len(opener.requests), 1)

        # Segunda llamada: DEBE salir de caché sin volver a llamar a opener
        prop2 = proponer(
            cui="100",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        self.assertEqual(prop2.codigos, ["0001"])
        self.assertEqual(len(opener.requests), 1)  # No aumentó

    def test_reintento_404_sin_require_parameters(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        texto = "Obra en localidad de Churin."
        intentos = []

        def handler(req):
            data = json.loads(req.data.decode("utf-8"))
            intentos.append(data)
            if len(intentos) == 1:
                # Primer intento: simula 404 por incompatibilidad con require_parameters
                self.assertIn("provider", data)
                raise urllib.error.HTTPError(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    code=404,
                    msg="Filter by Parameters",
                    hdrs={},
                    fp=io.BytesIO(b'{"error": "Filter by Parameters"}'),
                )
            # Segundo intento: ya no debe tener provider
            self.assertNotIn("provider", data)
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "localidad de Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.00012, "prompt_tokens": 1000, "completion_tokens": 60},
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="101",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        self.assertEqual(prop.codigos, ["0001"])
        self.assertEqual(len(intentos), 2)

    def test_manejo_429_con_backoff(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        texto = "Obra en localidad de Churin."
        intentos = []

        def handler(req):
            intentos.append(req)
            if len(intentos) < 3:
                raise urllib.error.HTTPError(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    code=429,
                    msg="Rate Limit",
                    hdrs={},
                    fp=io.BytesIO(b'{"error": "Too Many Requests"}'),
                )
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "localidad de Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.00010, "prompt_tokens": 900, "completion_tokens": 50},
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="102",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        self.assertEqual(prop.codigos, ["0001"])
        self.assertEqual(len(intentos), 3)
        self.assertEqual(len(self.sleep_calls), 2)
        # Verifica backoff exponencial
        self.assertTrue(self.sleep_calls[1] > self.sleep_calls[0])

    def test_respaldo_a_deepseek_si_falla_primario(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        texto = "Obra en localidad de Churin."
        modelos_llamados = []

        def handler(req):
            data = json.loads(req.data.decode("utf-8"))
            m = data["model"]
            modelos_llamados.append(m)
            if m == MODELO_PRIMARIO:
                # Falla siempre para el modelo primario
                raise urllib.error.HTTPError(
                    url="https://openrouter.ai/api/v1/chat/completions",
                    code=500,
                    msg="Internal Server Error",
                    hdrs={},
                    fp=io.BytesIO(b'{"error": "Internal Error"}'),
                )
            # El modelo de respaldo responde con éxito
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "localidad de Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.00018, "prompt_tokens": 1100, "completion_tokens": 70},
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="103",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        self.assertEqual(prop.codigos, ["0001"])
        self.assertEqual(prop.modelo, MODELO_RESPALDO)
        self.assertIn(MODELO_PRIMARIO, modelos_llamados)
        self.assertIn(MODELO_RESPALDO, modelos_llamados)

    def test_descarte_por_cita_no_literal(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        # El texto no contiene "localidad de Huacho"
        texto = "Mejoramiento del reservorio en Churin."

        def handler(req):
            content = json.dumps({
                "mencionados": ["0001"],
                "nivel": "A",
                "evidencia": "localidad de Huacho",  # Cita inventada
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.0001, "prompt_tokens": 800, "completion_tokens": 50},
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="104",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        # La cita inventada descarta la propuesta
        self.assertEqual(prop.codigos, [])
        self.assertEqual(prop.citas, "")

    def test_descarte_de_codigos_fuera_de_candidatos(self):
        cands = [Candidato(codigo="0001", nombre="CHURIN", ubigeo="150901")]
        texto = "Mejoramiento del servicio en Churin y Huacho."

        def handler(req):
            content = json.dumps({
                "mencionados": ["0001", "9999"],  # 9999 no existe en cands
                "nivel": "B",
                "evidencia": "Churin",
                "tipo_obra": "agua potable",
                "ambito": "rural",
            })
            return FakeHTTPResponse({
                "choices": [{"message": {"content": content}}],
                "usage": {"cost": 0.0001, "prompt_tokens": 800, "completion_tokens": 50},
            })

        opener = MockOpener(handler)
        prop = proponer(
            cui="105",
            texto=texto,
            candidatos=cands,
            api_key="sk-test-fake-key",
            cache_path=self.cache_file,
            opener=opener,
            sleep_fn=self.fake_sleep,
        )
        # Solo se conserva 0001
        self.assertEqual(prop.codigos, ["0001"])
        self.assertEqual(prop.citas, "Churin")


if __name__ == "__main__":
    unittest.main()

