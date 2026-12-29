"""G1-G4 del importador T2 con N1.5 final contra una BD PostGIS desechable (carga completa, ~6 min por carga).

Requiere: BD PostGIS (la de pytest-django), `T2_ZIP` (resultados_T2.zip) y `T2_CCPP_ZIP` (t2_paquete.zip, no versionado).
Se salta con motivo si faltan. Las cifras reales de la última ejecución están en
`modulos/territorio_olmoearth/docs/qa/INFORME_CARGA_ORIGINAL_T2.md`.
"""

from __future__ import annotations

import os
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection

ZIP_T2 = Path(os.environ.get("T2_ZIP", "data/local/t2_colab/resultados_T2.zip"))
ZIP_CCPP = Path(os.environ.get("T2_CCPP_ZIP", "data/local/t2_colab/t2_paquete.zip"))
MAPA = Path(__file__).resolve().parents[3] / "data/local/t2_colab/n2_a_n15_final.csv"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not ZIP_T2.is_file(), reason="ZIP T2 no disponible (variable T2_ZIP)"),
    pytest.mark.skipif(not ZIP_CCPP.is_file(), reason="ZIP CCPP no disponible (variable T2_CCPP_ZIP)"),
]


def _importar(*extra, ccpp=True):
    out = StringIO()
    args = ["--ccpp-zip", str(ZIP_CCPP)] if ccpp else []
    call_command("import_t2_original", "--zip", str(ZIP_T2), *args, *extra, stdout=out)
    return out.getvalue()


@pytest.mark.django_db(transaction=True)
def test_carga_completa_g1_g2_g3_g4():
    from apps.catalog import t2_verificacion as V
    from apps.catalog.models import T2Node, T2Version

    # G4: --dry-run no escribe
    call_command("import_t2_original", "--zip", str(ZIP_T2), "--dry-run", stdout=StringIO())
    assert T2Node.objects.count() == 0 and T2Version.objects.count() == 0

    texto = _importar()
    assert "N1.5=454" in texto and "N2=2434" in texto
    version = T2Version.objects.get().id
    notas = T2Version.objects.get().notas
    import hashlib
    assert f"n15_map_sha256={hashlib.sha256(MAPA.read_bytes()).hexdigest()}" in notas

    with connection.cursor() as cur:
        r1 = V.g1(cur, version, ZIP_T2, MAPA)
        r2 = V.g2(cur, version, r1.pop("_artifact"))
        r3 = V.g3(cur, version, ZIP_T2, ZIP_CCPP)
        r3b = V.g3_bordes(cur, version, ZIP_CCPP)
        r2h = V.g2_huecos_nacionales(cur, version, V.read_artifact(ZIP_T2))
        hashes = V.g4_hashes(cur, version)

    # G1
    assert r1["conteos"] == {"macro": 5, "region": 26, "n1": 130, "n1_5": 454, "n2": 2434}
    assert (r1["n2_regulares"], r1["n2_promovidos"]) == (2230, 204)
    assert (r1["ids_faltantes"], r1["ids_sobrantes"], r1["padres_distintos"]) == (0, 0, 0)
    assert r1["padre_n2_igual_al_csv"] == 2434 and r1["n1_5_runner_en_propiedades"] == 2434
    assert r1["n1_5_runner_como_nodos"] == 0
    assert r1["geom_original"]["distintos"] == 0 and r1["geom_original"]["geom_exacta"] == r1["geom_original"]["esperados"]
    assert r1["n1_5_geom_original_null"] == 454 and r1["otros_niveles_con_original_null"] == 0
    assert r1["promovidos_geom_original_igual_geo_prof_4"] == [204, 204]
    # G2
    for nivel, v in r2["validez"].items():
        assert (v["invalidas"], v["vacias"], v["srid_distinto"]) == (0, 0, 0), nivel
    for par, v in r2["padre_union_hijos"].items():
        assert v["max_m2"] <= 1.0, par
    for nivel in ("n2", "n1_5", "n1"):
        assert r2["solapes_hermanos"][nivel]["max_suma_por_padre_m2"] <= 1.0, nivel
    # Regla única de huecos: ningún anillo <10.000 m² (en la unión nacional ni en ningún nodo); los vacíos ≥10.000 m²
    # se derivan de los datos y coinciden con los de la fuente (sin lista de ids).
    assert r2h["derivada"]["menores_10000m2"] == 0 and r2["anillos"]["menores_10000m2"] == 0
    assert r2h["vacios_iguales_a_la_fuente"], (r2h["derivada"]["mayores_m2"], r2h["original"]["mayores_m2"])
    assert 400 < r2["solapes_regiones"]["mayores"][0][2] < 500 and tuple(r2["solapes_regiones"]["mayores"][0][:2]) == ("LAMBAYEQUE", "PIURA")
    assert r2["iou"]["n1"]["bajo_0.9999"] == 0 and r2["iou"]["n2"]["bajo_0.9999"] == 0
    # G3
    assert r3["ccpp_insumo"] == 94922 and r3["filas_asignacion"] == 94922 and r3["ccpp_distintos"] == 94922
    assert r3["vecindad"]["filas"] == r3["vecindad"]["con_distancia"]
    assert r3["categoria_mal_clasificada"] == 0 and r3["suma_categorias_distinta_de_n_ccpp"] == 0
    for par, v in r3["suma_hijos_padre"].items():
        assert (v["pob_distinta"], v["n_ccpp_distinta"]) == (0, 0), par
    # pob = suma de CCPP (28.991.212); pob_obs del zip (29.077.192) = CCPP + 85.980 (distrito 130112 sin CCPP);
    # pob del zip (29.845.986) = pob_obs + 768.794 imputados por censura.
    assert r3["total_macro"]["pob"] == 28991212 and r3["total_macro"]["pob_obs"] == r3["total_zip_arbol_raiz"]["pob_obs"] == 29077192
    assert r3["total_zip_arbol_raiz"]["pob"] == 29845986 and r3["total_macro"]["n_ccpp"] == 94922
    hn = r3["hoja_nodo"]
    assert (hn["n2_distinto"], hn["n1_5_runner_distinto"], hn["n1_5_final_distinto_de_padre_n2"], hn["n1_distinto"]) == (0, 0, 0, 0)
    assert r3b["ambiguos"] == 0 and r3b["a_1m_del_borde"] == 9
    assert tuple(r3["lindero"][0][:3]) == ("contiene", "CAJAMARCA_2.2.2", "CAJAMARCA_2.G3")
    assert r3["n_hojas_distinto_n_ccpp"]["n1_5"]["n"] == 5

    # G4: idempotencia (misma versión) y --version distinta
    _importar()
    with connection.cursor() as cur:
        assert V.g4_hashes(cur, version) == hashes
    assert T2Node.objects.filter(version_id=version).count() == 454 + 2434 + 130 + 26 + 5
    _importar("--version", "t2-final-alt", ccpp=False)
    assert T2Version.objects.count() == 2
    assert T2Node.objects.filter(version_id="t2-final-alt").count() == T2Node.objects.filter(version_id=version).count()
