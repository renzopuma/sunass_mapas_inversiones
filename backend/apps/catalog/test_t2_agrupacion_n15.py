"""Tests de la agrupación compacta N1.5 (datos sintéticos + integración CUSCO `slow`)."""

from __future__ import annotations

import csv
import os
from pathlib import Path

import pytest
from shapely.geometry import box
from shapely.ops import unary_union

from apps.catalog.t2_forma import agrupacion_n15 as A

LON0, LAT0, PASO = -72.0, -13.0, 0.01
ZIP_T2 = Path(os.environ.get("T2_ZIP", "data/local/t2_colab/resultados_T2.zip"))


def _celda(r: int, c: int):
    return box(LON0 + c * PASO, LAT0 + r * PASO, LON0 + (c + 1) * PASO, LAT0 + (r + 1) * PASO)


def _stats(i: str, valores: tuple[float, ...], n: int = 100, mu_soc: float = 0.0) -> A.N2Stats:
    sq = tuple(int(round(v * n)) for v in valores)
    q4 = tuple(int(round(v * v * n)) for v in valores)
    return A.N2Stats(i, n, 10, 1, 1, sq, q4, 1.0, mu_soc)


def _grilla(filas: int, cols: int, valor):
    ids = [f"N{r}_{c}" for r in range(filas) for c in range(cols)]
    geoms = {f"N{r}_{c}": _celda(r, c) for r in range(filas) for c in range(cols)}
    stats = {f"N{r}_{c}": _stats(f"N{r}_{c}", valor(r, c)) for r in range(filas) for c in range(cols)}
    return ids, geoms, stats


def _correr(ids, geoms, stats, params):
    n1_de = {i: "X_1" for i in ids}
    return A.agrupar_jerarquia(n1_de, stats, geoms, params)


def _pp_medio(res, geoms, stats):
    vals = [A.propiedades_grupo(m, stats, A.geometria_grupo(m, geoms))["polsby_popper"] for m in res.grupos.values()]
    return sum(vals) / len(vals)


def test_ward_fisico_equivale_a_delta_sse():
    a, b = _stats("a", (1.0, 2.0), 30), _stats("b", (4.0, 0.5), 70)
    uni_sq = tuple(x + y for x, y in zip(a.sq, b.sq))
    uni_q4 = tuple(x + y for x, y in zip(a.q4, b.q4))
    esperado = (
        A.sse_fisico_bruto(100, uni_sq, uni_q4)
        - A.sse_fisico_bruto(a.n_px, a.sq, a.q4)
        - A.sse_fisico_bruto(b.n_px, b.sq, b.q4)
    )
    assert A._ward_fisico(a.n_px, a.sq, b.n_px, b.sq) == pytest.approx(esperado, rel=1e-9)


def test_particion_exacta_y_tope_de_tamano():
    ids, geoms, stats = _grilla(4, 5, lambda r, c: (float(r), float(c)))
    res = _correr(ids, geoms, stats, A.Params(max_n2=6))
    miembros = [m for g in res.grupos.values() for m in g]
    assert sorted(miembros) == sorted(ids)  # cada N2 exactamente una vez
    assert all(1 <= len(g) <= 6 for g in res.grupos.values())
    assert len(res.grupos) >= 2  # 20 N2 > max_n2
    union = unary_union([A.geometria_grupo(g, geoms) for g in res.grupos.values()])
    assert union.symmetric_difference(unary_union(list(geoms.values()))).area == pytest.approx(0.0, abs=1e-18)
    assert all(k.startswith("X_1.G") for k in res.grupos)
    assert {res.n2_a_nuevo[i] for i in ids} == set(res.grupos)


def test_determinismo_e_idempotencia():
    ids, geoms, stats = _grilla(5, 5, lambda r, c: (float((r * 7 + c * 3) % 5), float(c)))
    p = A.Params(max_n2=5)
    a, b = _correr(ids, geoms, stats, p), _correr(list(reversed(ids)), geoms, stats, p)
    assert a.grupos == b.grupos
    assert a.n2_a_nuevo == b.n2_a_nuevo


def test_un_n1_pequeno_puede_quedar_en_un_grupo():
    ids, geoms, stats = _grilla(2, 2, lambda r, c: (0.0, 0.0))
    res = _correr(ids, geoms, stats, A.Params(max_n2=6))
    assert len(res.grupos) == 1
    assert res.grupos["X_1.G1"] == tuple(sorted(ids))


def test_forma_prefiere_grupos_compactos():
    # Ward puro agrupa por filas (tiras de 1x4, PP medio 0,53); con penalización de forma salen bloques más compactos (0,64).
    ids, geoms, stats = _grilla(4, 4, lambda r, c: (float(r), c * 0.5))
    sin_forma = _correr(ids, geoms, stats, A.Params(max_n2=4, lam=0.0, pp_min=0.0))
    con_forma = _correr(ids, geoms, stats, A.Params(max_n2=4, lam=6.0, pp_min=0.0))
    assert _pp_medio(con_forma, geoms, stats) > _pp_medio(sin_forma, geoms, stats)


def test_pp_min_bloquea_fusiones_alargadas():
    ids, geoms, stats = _grilla(1, 6, lambda r, c: (0.0, 0.0))  # tira 1x6: PP bajo al crecer
    estricto = _correr(ids, geoms, stats, A.Params(max_n2=6, pp_min=0.7))
    libre = _correr(ids, geoms, stats, A.Params(max_n2=6, pp_min=0.0))
    assert len(estricto.grupos) > len(libre.grupos) == 1


def test_isla_se_conecta_y_se_marca():
    ids = ["A", "B", "C"]
    geoms = {"A": _celda(0, 0), "B": _celda(0, 1), "C": _celda(0, 10)}  # C no toca a nadie
    stats = {i: _stats(i, (float(k), 0.0)) for k, i in enumerate(ids)}
    res = _correr(ids, geoms, stats, A.Params(max_n2=3, pp_min=0.0))
    assert res.artificiales["X_1"] == [("B", "C")]
    assert sorted(m for g in res.grupos.values() for m in g) == ids


def test_adyacencia_por_frontera_y_no_por_vertice():
    geo = A.preparar_geo(["A", "B", "D"], {"A": _celda(0, 0), "B": _celda(0, 1), "D": _celda(1, 1)})
    aristas, art = A.construir_adyacencia(geo)
    assert ("A", "B") in aristas and aristas[("A", "B")] > 1000.0
    assert ("A", "D") not in aristas or art  # A y D solo comparten un vértice
    assert ("B", "D") in aristas


def test_escribir_csv(tmp_path):
    destino = tmp_path / "equiv.csv"
    A.escribir_csv(destino, [("b", "o2", "n2", "N1"), ("a", "o1", "n1", "N1")])
    filas = list(csv.reader(destino.read_text(encoding="utf-8").splitlines()))
    assert filas[0] == ["id_n2", "n1_5_original", "n1_5_nuevo", "n1"]
    assert filas[1][0] == "a"


def test_region_en_exactamente_5_n1_y_n15_dentro():
    ids, geoms, stats = _grilla(6, 6, lambda r, c: (float(r), float(c)))
    reg = {i: "R" for i in ids}
    p1, p15 = A.Params(lam=2.0), A.Params(max_n2=4, pp_min=0.0)
    r1, r15 = A.flujo_completo(reg, {i: "R_1" for i in ids}, stats, geoms, p1, p15)
    assert sorted(r1.grupos) == [f"R_G{k}" for k in range(1, 6)]
    assert sorted(m for g in r1.grupos.values() for m in g) == sorted(ids)
    assert all(r15.n1_de[g] == r1.n2_a_nuevo[r15.grupos[g][0]] for g in r15.grupos)  # N1.5 contenido en un N1
    for n1, ms in r1.grupos.items():  # N1.5 son particion exacta de su N1
        hijos = [m for g, p in r15.n1_de.items() if p == n1 for m in r15.grupos[g]]
        assert sorted(hijos) == sorted(ms)
    r1b, r15b = A.flujo_completo(reg, {i: "R_1" for i in ids}, stats, geoms, p1, p15)
    assert r1.grupos == r1b.grupos and r15.grupos == r15b.grupos


def test_flag_n1_original_conserva_los_n1():
    ids, geoms, stats = _grilla(4, 4, lambda r, c: (float(r), float(c)))
    reg = {i: "R" for i in ids}
    orig = {i: ("R_1" if int(i[1]) < 2 else "R_2") for i in ids}
    r1, r15 = A.flujo_completo(reg, orig, stats, geoms, A.Params(), A.Params(max_n2=4, pp_min=0.0), n1_original=True)
    assert sorted(r1.grupos) == ["R_1", "R_2"]
    assert all(r15.n1_de[g] in ("R_1", "R_2") for g in r15.grupos)


def test_cota_minima_evita_n1_diminutos():
    ids, geoms, stats = _grilla(1, 10, lambda r, c: (10.0 ** (c / 3), 0.0))  # Ward puro deja 4 N2 sueltos y un bloque de 6
    reg = {i: "R" for i in ids}
    sin = A.agrupar_regiones(reg, stats, geoms, A.Params(lam=0.0))
    con = A.agrupar_regiones(reg, stats, geoms, A.Params(lam=0.0, min_frac_n2=0.2))
    assert min(len(g) for g in sin.grupos.values()) == 1
    assert min(len(g) for g in con.grupos.values()) >= 2


@pytest.mark.slow
@pytest.mark.skipif(not ZIP_T2.exists(), reason="ZIP T2 no disponible")
def test_integracion_cusco():
    from apps.catalog.t2_forma.derivacion import _planar_area_m2, derive_geometries, read_artifact

    art = derive_geometries(read_artifact(ZIP_T2))
    stats = A.construir_stats_n2(art, ZIP_T2)
    geoms = {i: n.geom for i, n in art.nodes["n2"].items()}
    n1_de = {i: art.nodes["n1_5"][n.padre_id].padre_id for i, n in art.nodes["n2"].items()}
    cusco = sorted({v for v in n1_de.values() if v.startswith("CUSCO_")})
    p = A.Params(max_n2=8)
    r1 = A.agrupar_jerarquia(n1_de, stats, geoms, p, n1_ids=cusco)
    r2 = A.agrupar_jerarquia(n1_de, stats, geoms, p, n1_ids=cusco)
    assert r1.grupos == r2.grupos
    esperados = sorted(i for i, n1 in n1_de.items() if n1 in cusco)
    assert sorted(m for g in r1.grupos.values() for m in g) == esperados
    for n1 in cusco:
        gs = [A.geometria_grupo(m, geoms) for k, m in r1.grupos.items() if r1.n1_de[k] == n1]
        assert _planar_area_m2(unary_union(gs).symmetric_difference(art.nodes["n1"][n1].geom)) <= 1.0
        assert len(gs) >= 2
