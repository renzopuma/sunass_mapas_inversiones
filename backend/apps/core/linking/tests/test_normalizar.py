import json
import os
import unittest
from apps.core.linking.normalizar import (
    CONTEXTO_ADMIN,
    detectar_tipo,
    norm,
    norm_name_variants,
    normalizar_inversion,
)


class TestNormalizar(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(norm("San José (Barrio)"), "SAN JOSE BARRIO")
        self.assertEqual(norm("  ÁÉÍÓÚ ñ   "), "AEIOU N")
        self.assertEqual(norm(None), "")

    def test_norm_name_variants(self):
        v = norm_name_variants("NUEVO PROGRESO (SECTOR 1)")
        self.assertIn("NUEVO PROGRESO SECTOR 1", v)
        self.assertIn("NUEVO PROGRESO", v)
        self.assertIn("SECTOR 1", v)

    def test_detectar_tipo(self):
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "PROYECTO DE INVERSION"}), "PI")
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "PIP MAYOR (SNIP)"}), "PIP")
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "PIP MENOR (SNIP)"}), "PIP")
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "INVERSIONES IOARR"}), "IOARR")
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "INTERVENCIONES IRI"}), "IRI")
        self.assertEqual(detectar_tipo({}), "XY")
        self.assertEqual(detectar_tipo(None), "XY")
        self.assertEqual(detectar_tipo({"TIPO_INVERSION": "OTRA COSA"}), "OTRO")

    def test_normalizar_inversion_pi(self):
        d = {
            "cui": "123456",
            "ubigeo": "010101",
            "nombre": "CREACION DEL SERVICIO",
            "raw_payload": {
                "TIPO_INVERSION": "PROYECTO DE INVERSION",
                "ALTERNATIVA": "ALTERNATIVA TECNICA 1 " * 100,
            },
        }
        res = normalizar_inversion(d)
        self.assertEqual(res["cui"], "123456")
        self.assertEqual(res["tipo"], "PI")
        self.assertTrue(res["texto"].startswith("CREACION DEL SERVICIO\nALTERNATIVA: ALTERNATIVA TECNICA 1"))
        # El corte de alternativa es como máximo 1800 caracteres
        alt_part = res["texto"].split("\nALTERNATIVA: ")[1]
        self.assertLessEqual(len(alt_part), 1800)

    def test_normalizar_inversion_xy(self):
        d = {
            "cui": "987654",
            "ubigeo": "160703",
            "raw_payload": {
                "NOMBRE_PRO": "PROYECTO XY",
                "NOMBRE_LOC": "LOCALIDAD A",
                "ID_CCPP": "1607030005",
                "X": "-4.465",
                "Y": "-77.539",
            },
        }
        res = normalizar_inversion(d)
        self.assertEqual(res["tipo"], "XY")
        self.assertEqual(res["texto"], "PROYECTO XY")
        self.assertEqual(res["nombre_loc"], "LOCALIDAD A")
        self.assertEqual(res["id_ccpp"], "1607030005")
        self.assertAlmostEqual(res["lat"], -4.465)
        self.assertAlmostEqual(res["lon"], -77.539)

    def test_contexto_admin(self):
        self.assertTrue(CONTEXTO_ADMIN.search("DISTRITO DE"))
        self.assertTrue(CONTEXTO_ADMIN.search("PROVINCIA"))
        self.assertTrue(CONTEXTO_ADMIN.search("REGION DEL"))
        self.assertFalse(CONTEXTO_ADMIN.search("COMUNIDAD"))


if __name__ == "__main__":
    unittest.main()
