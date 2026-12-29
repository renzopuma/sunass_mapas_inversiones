"""Tests del método final N1.5 (Leiden + tope + refinamiento). Corren sin igraph/leidenalg (motor Louvain propio);
los que exigen leidenalg se saltan con motivo. La integración sobre CUSCO está marcada `slow`."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import MultiPolygon, box
from shapely.ops import unary_union

from apps.catalog.t2_forma import agrupacion_n15 as A
from apps.catalog.t2_forma import agrupacion_n15_final as F
from apps.catalog.t2_forma.derivacion import SourceNode, T2Artifact

LON0, LAT0, PASO = -72.0, -13.0, 0.01
ZIP_T2 = Path(os.environ.get("T2_ZIP", "data/local/t2_colab/resultados_T2.zip"))
LOUV = F.ParamsFinal(motor="louvain_propio", mu=2.0)


def _celda(r, c):
    return box(LON0 + c * PASO, LAT0 + r * PASO, LON0 + (c + 1) * PASO, LAT0 + (r + 1) * PASO)


def _stats(i, v, n=100, soc=0.0):
    sq = tuple(int(round(x * n)) for x in v)
    q4 = tuple(int(round(x * x * n)) for x in v)
    return A.N2Stats(i, n, 10, 1, 1, sq, q4, 1.0, soc)


def _grilla(filas, cols, valor):
    ids = [f"N{r}_{c}" for r in range(filas) for c in range(cols)]
    geoms = {f"N{r}_{c}": _celda(r, c) for r in range(filas) for c in range(cols)}
    st = {f"N{r}_{c}": _stats(f"N{r}_{c}", valor(r, c), soc=0.1 * c) for r in range(filas) for c in range(cols)}
    return ids, geoms, st


def test_louvain_propio_separa_dos_bloques():
    aff = np.zeros((6, 6))
    for a, b in ((0, 1), (1, 2), (0, 2), (3, 4), (4, 5), (3, 5)):
        aff[a, b] = aff[b, a] = 1.0
    aff[2, 3] = aff[3, 2] = 0.05
    memb = F._louvain_propio(aff, 1.0)
    assert len(set(memb.tolist())) == 2 and memb[0] == memb[1] == memb[2] != memb[3] == memb[4] == memb[5]


def test_particionar_k_alcanza_k():
    ids, geoms, st = _grilla(4, 6, lambda r, c: (float(r), float(c)))
    esp = F.construir_espacio(st)
    ctx = F.construir_ctx("X_1", ids, st, A.preparar_geo(ids, geoms), esp)
    lab = F.particionar_k(F.afinidad(ctx), 4, "louvain_propio", 0)
    assert len(set(lab.tolist())) == 4


def test_flujo_particion_exacta_tope_y_ids():
    ids, geoms, st = _grilla(5, 6, lambda r, c: (float(r) * 2, float(c)))
    n1 = {i: "X_1" for i in ids}
    r = F.agrupar_n15_final(n1, st, geoms, LOUV, k_por_n1={"X_1": 4})
    assert sorted(m for g in r.grupos.values() for m in g) == sorted(ids)
    assert max(len(g) for g in r.grupos.values()) <= 8
    assert all(k.startswith("X_1.G") for k in r.grupos)
    firsts = [g[0] for _, g in sorted(r.grupos.items(), key=lambda kv: int(kv[0].split(".G")[1]))]
    assert firsts == sorted(firsts)  # k por orden del menor id de N2
    ctx = r.ctxs["X_1"]
    pos = {i: k for k, i in enumerate(ctx.ids)}
    assert all(ctx.conexo([pos[x] for x in m]) for m in r.grupos.values())
    union = unary_union([A.geometria_grupo(m, geoms) for m in r.grupos.values()])
    assert union.symmetric_difference(unary_union(list(geoms.values()))).area == pytest.approx(0.0, abs=1e-18)


def test_determinismo_e_idempotencia():
    ids, geoms, st = _grilla(5, 5, lambda r, c: (float((r * 7 + c * 3) % 5), float(c)))
    n1 = {i: "X_1" for i in ids}
    a = F.agrupar_n15_final(n1, st, geoms, LOUV, k_por_n1={"X_1": 4})
    b = F.agrupar_n15_final(dict(reversed(list(n1.items()))), st, geoms, LOUV, k_por_n1={"X_1": 4})
    assert a.grupos == b.grupos and a.n2_a_nuevo == b.n2_a_nuevo


def test_tope_divide_si_k_es_insuficiente():
    ids, geoms, st = _grilla(3, 6, lambda r, c: (0.0, 0.0))  # 18 N2, K=1: un solo bloque de 18 > 8
    n1 = {i: "X_1" for i in ids}
    r = F.agrupar_n15_final(n1, st, geoms, F.ParamsFinal(motor="louvain_propio", mu=None), k_por_n1={"X_1": 1})
    assert max(len(g) for g in r.grupos.values()) <= 8
    assert r.diagnostico["X_1"]["divisiones_tope"] >= 2 and len(r.grupos) >= 3


def test_sin_tope_ni_refinamiento_respeta_k():
    ids, geoms, st = _grilla(4, 6, lambda r, c: (float(r), float(c)))
    n1 = {i: "X_1" for i in ids}
    r = F.agrupar_n15_final(n1, st, geoms, F.ParamsFinal(motor="louvain_propio", max_n2=None, mu=None), k_por_n1={"X_1": 3})
    assert len(r.grupos) == 3


def test_motor_leidenalg_si_esta_instalado():
    if not F.motor_disponible():
        pytest.skip("igraph/leidenalg no instalados (solo en el venv de experimentos); se usa el Louvain propio")
    ids, geoms, st = _grilla(4, 6, lambda r, c: (float(r), float(c)))
    n1 = {i: "X_1" for i in ids}
    p = F.ParamsFinal(motor="leidenalg", mu=2.0)
    a = F.agrupar_n15_final(n1, st, geoms, p, k_por_n1={"X_1": 4})
    assert a.grupos == F.agrupar_n15_final(n1, st, geoms, p, k_por_n1={"X_1": 4}).grupos
    assert a.diagnostico["X_1"]["motor"] == "leidenalg"


def test_params_validos():
    with pytest.raises(ValueError):
        F.ParamsFinal(metodo="ward")
    with pytest.raises(ValueError):
        F.ParamsFinal(motor="otro")


def _artefacto_sintetico():
    """Región 4x6: 1 N1, 2 N1.5 del runner (mitades), 24 N2 (uno de ellos 'promovido')."""

    def nodo(i, nivel, padre, g, depth, props=None):
        m = g if g.geom_type == "MultiPolygon" else MultiPolygon([g])
        return SourceNode(i, nivel, padre, depth, m, bytes(m.wkb),
                          props or {"pob": 0, "pob_obs": 0, "n_hojas": 0, "n_ccpp": 0, "n_hijos": 0}, geom=m)

    n2 = {}
    for r in range(4):
        for c in range(6):
            i = f"N{r}_{c}"
            padre = "R_1.1" if c < 3 else "R_1.2"
            n2[i] = nodo(i, "n2", padre, _celda(r, c), 5, {"pob": 10 + c, "pob_obs": 1, "n_hojas": 2, "n_ccpp": 1, "n_hijos": 0})
    n2["N0_0"].es_terminal_promovido = True
    todo = unary_union([n.geom for n in n2.values()])
    n15 = {"R_1.1": nodo("R_1.1", "n1_5", "R_1", unary_union([n2[f"N{r}_{c}"].geom for r in range(4) for c in range(3)]), 4),
           "R_1.2": nodo("R_1.2", "n1_5", "R_1", unary_union([n2[f"N{r}_{c}"].geom for r in range(4) for c in range(3, 6)]), 4)}
    n1 = {"R_1": nodo("R_1", "n1", "R", todo, 3)}
    reg = {"R": nodo("R", "region", "M", todo, 2)}
    mac = {"M": nodo("M", "macro", None, todo, 1)}
    return T2Artifact(Path("sintetico.zip"), "0", {"macro": mac, "region": reg, "n1": n1, "n1_5": n15, "n2": n2})


def test_aplicar_agrupacion_n15_y_validar():
    art = _artefacto_sintetico()
    # reparto por filas (el del runner era por columnas)
    mapa = {i: ("R_1.G1" if int(i[1]) < 2 else "R_1.G2") for i in art.nodes["n2"]}
    F.aplicar_agrupacion_n15(art, mapa)
    assert sorted(art.nodes["n1_5"]) == ["R_1.G1", "R_1.G2"]
    assert len(art.nodes["n2"]) == 24
    assert art.nodes["n2"]["N0_0"].padre_id == "R_1.G1"
    assert art.nodes["n2"]["N0_0"].propiedades["n1_5_runner_id"] == "R_1.1"
    assert art.nodes["n2"]["N0_0"].es_terminal_promovido
    g1 = art.nodes["n1_5"]["R_1.G1"]
    assert g1.propiedades["n_hijos"] == 12 and g1.propiedades["pob"] == sum(10 + c for r in range(4) for c in range(6) if r < 2)
    assert g1.propiedades["area_km2"] > 0 and 0 < g1.propiedades["polsby_popper"] <= 1
    assert art.nodes["n1"]["R_1"].propiedades["n_hijos"] == 2
    val = F.validar_jerarquia_final(art)
    assert val["residual_n1_vs_n15_max_m2"] == 0.0 and val["n2_por_n15_max"] == 12


def test_aplicar_rechaza_mapa_incompleto():
    art = _artefacto_sintetico()
    with pytest.raises(ValueError):
        F.aplicar_agrupacion_n15(art, {"N0_0": "R_1.G1"})


def _csv_mapa(tmp_path, filas, cabecera="id_n2,n1,n1_5_final,n1_5_runner"):
    destino = tmp_path / "mapa.csv"
    destino.write_text(cabecera + "\n" + "\n".join(",".join(f) for f in filas) + "\n", encoding="utf-8")
    return destino


def _filas_validas(art):
    return [(i, "R_1", "R_1.G1" if int(i[1]) < 2 else "R_1.G2", n.padre_id) for i, n in art.nodes["n2"].items()]


def test_leer_mapa_valida_y_devuelve_mapa(tmp_path):
    art = _artefacto_sintetico()
    mapa = F.leer_mapa_n15(_csv_mapa(tmp_path, _filas_validas(art)), art)
    assert set(mapa) == set(art.nodes["n2"]) and set(mapa.values()) == {"R_1.G1", "R_1.G2"}


@pytest.mark.parametrize("fallo", ["cabecera", "falta", "sobra", "duplicado", "n1", "runner", "id", "mezcla"])
def test_leer_mapa_rechaza_mapas_invalidos(tmp_path, fallo):
    art = _artefacto_sintetico()
    filas = _filas_validas(art)
    cab = "id_n2,n1,n1_5_final,n1_5_runner"
    if fallo == "cabecera":
        cab = "id,n1,final,runner"
    elif fallo == "falta":
        filas = filas[1:]
    elif fallo == "sobra":
        filas = filas + [("ZZ", "R_1", "R_1.G1", "R_1.1")]
    elif fallo == "duplicado":
        filas = filas + [filas[0]]
    elif fallo == "n1":
        filas[0] = (filas[0][0], "OTRO", filas[0][2], filas[0][3])
    elif fallo == "runner":
        filas[0] = (filas[0][0], filas[0][1], filas[0][2], "R_1.9")
    elif fallo == "id":
        filas[0] = (filas[0][0], "R_1", "OTRO.G1", filas[0][3])
    elif fallo == "mezcla":
        art.nodes["n1_5"]["R_1.2"].padre_id = "R_2"  # el N1 del N2 ya no coincide con R_1 en parte de los N2
    with pytest.raises(ValueError):
        F.leer_mapa_n15(_csv_mapa(tmp_path, filas, cab), art)


@pytest.mark.slow
@pytest.mark.skipif(not ZIP_T2.exists(), reason="ZIP T2 no disponible")
def test_integracion_cusco():
    from apps.catalog.t2_forma.derivacion import derive_geometries, read_artifact

    art = derive_geometries(read_artifact(ZIP_T2))
    stats = A.construir_stats_n2(art, ZIP_T2)
    p = F.ParamsFinal(motor="louvain_propio")  # no exige leidenalg
    r = F.agrupar_artifact(art, stats, p)
    assert F.agrupar_artifact(art, stats, p).grupos == r.grupos
    assert max(len(m) for m in r.grupos.values()) <= 8
    assert sorted(r.n2_a_nuevo) == sorted(art.nodes["n2"])
    F.aplicar_agrupacion_n15(art, r.n2_a_nuevo)
    val = F.validar_jerarquia_final(art)
    assert val["n2"] == 2434 and val["n1"] == 130 and val["n2_por_n15_max"] <= 8
    cusco = [n for k, n in art.nodes["n1_5"].items() if k.startswith("CUSCO_")]
    assert cusco and all(n.propiedades["n_hijos"] >= 1 for n in cusco)


# --------------------------------------------------------------------------- convexidad (nu) y entrelazamiento (xi)
def _grilla_datos():
    ids, geoms, st = _grilla(6, 6, lambda r, c: (float((r * 5 + c * 3) % 7), float((r + 2 * c) % 4)))
    return ids, geoms, st, {i: "X_1" for i in ids}


def test_nu_cero_xi_cero_es_el_resultado_anterior_identico():
    ids, geoms, st, n1 = _grilla_datos()
    base = F.agrupar_n15_final(n1, st, geoms, F.ParamsFinal(motor="louvain_propio", mu=8.0), k_por_n1={"X_1": 5})
    cero = F.agrupar_n15_final(n1, st, geoms, F.ParamsFinal(motor="louvain_propio", mu=8.0, nu=0.0, xi=0.0),
                               k_por_n1={"X_1": 5})
    assert base.grupos == cero.grupos and base.n2_a_nuevo == cero.n2_a_nuevo
    assert base.diagnostico == cero.diagnostico


def test_solidez_de_ctx_coincide_con_la_envolvente_de_la_union():
    ids, geoms, st, _ = _grilla_datos()
    geo = A.preparar_geo(ids, geoms)
    ctx = F.construir_ctx("X_1", ids, st, geo, F.construir_espacio(st))
    idx = [0, 1, 6, 12, 13]   # forma en escalera
    union = A._proyectar(unary_union([geoms[ctx.ids[i]] for i in idx]))
    assert ctx.solidez(idx) == pytest.approx(union.area / union.convex_hull.area, rel=1e-9)
    assert ctx.solape_hulls([0, 1, 2], [3, 4, 5]) >= 0.0


def test_con_nu_y_xi_la_particion_sigue_siendo_valida():
    ids, geoms, st, n1 = _grilla_datos()
    r = F.agrupar_n15_final(n1, st, geoms, F.ParamsFinal(motor="louvain_propio", mu=8.0, nu=10.0, xi=5.0),
                            k_por_n1={"X_1": 5})
    assert sorted(m for g in r.grupos.values() for m in g) == sorted(ids)
    assert max(len(g) for g in r.grupos.values()) <= 8
    ctx = r.ctxs["X_1"]
    pos = {i: k for k, i in enumerate(ctx.ids)}
    assert all(ctx.conexo([pos[x] for x in m]) for m in r.grupos.values())
