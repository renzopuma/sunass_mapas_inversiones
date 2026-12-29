import json
import os
import unittest
from apps.core.linking.reglas import (
    candidatos,
    cargar_seleccion_json,
    limpiar_fuente_datos,
    reglas,
    reglas_estrictas,
)
from apps.core.linking.tipos import Candidato


class TestPiloto2Reproduccion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures_dir = os.path.join(os.path.dirname(__file__), "fixtures")
        cls.seleccion_path = os.path.join(fixtures_dir, "seleccion.json")
        cls.reglas_path = os.path.join(fixtures_dir, "reglas.json")
        with open(cls.seleccion_path, encoding="utf-8") as f:
            cls.seleccion = json.load(f)
        with open(cls.reglas_path, encoding="utf-8") as f:
            cls.reglas_esperadas = json.load(f)

    def setUp(self):
        limpiar_fuente_datos()
        cargar_seleccion_json(self.seleccion_path)

    def test_reproduccion_exacta_300_cui_estricto(self):
        """Verifica que reglas_estrictas reproduzca exactamente los 300 CUI de piloto2 (0 discrepancias)."""
        discrepancias = []
        conteo_nivel_a = 0

        for item in self.seleccion:
            cui = item["cui"]
            esperado_estricto = self.reglas_esperadas[cui]["estricto"]

            # Evaluación vía contrato de reglas_estrictas(cui)
            resultado = reglas_estrictas(cui)

            if resultado.codigos != esperado_estricto:
                discrepancias.append(
                    f"CUI {cui}: obtenido {resultado.codigos} != esperado {esperado_estricto}"
                )

            if len(resultado.codigos) == 1:
                self.assertEqual(resultado.nivel, "A")
                conteo_nivel_a += 1
            else:
                self.assertNotEqual(resultado.nivel, "A")

        self.assertEqual(
            discrepancias,
            [],
            f"Se encontraron discrepancias en {len(discrepancias)} CUI:\n" + "\n".join(discrepancias[:10]),
        )
        # En piloto2 exactamente 174 CUI dan 1 CCPP (nivel A, 58.0%)
        self.assertEqual(conteo_nivel_a, 174)

    def test_reproduccion_exacta_300_cui_simple(self):
        """Verifica que reglas simples reproduzca exactamente los 300 CUI de piloto2."""
        discrepancias = []
        for item in self.seleccion:
            cui = item["cui"]
            esperado_simple = self.reglas_esperadas[cui]["simple"]
            obtenido_simple = reglas(item["texto"], item["candidatos"], estricto=False)
            if obtenido_simple != esperado_simple:
                discrepancias.append(
                    f"CUI {cui}: obtenido {obtenido_simple} != esperado {esperado_simple}"
                )

        self.assertEqual(discrepancias, [])

    def test_candidatos_contrato(self):
        """Verifica que candidatos(cui) devuelva lista de objetos Candidato."""
        cands = candidatos(self.seleccion[0]["cui"])
        self.assertGreater(len(cands), 0)
        self.assertIsInstance(cands[0], Candidato)
        self.assertEqual(cands[0].ubigeo, self.seleccion[0]["ubigeo"])


if __name__ == "__main__":
    unittest.main()
