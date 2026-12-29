"""Asignación zonal y agregación jerárquica de lluvia (sin base de datos)."""

import math

import numpy as np
import pytest
import shapely
from rasterio.transform import from_origin
from shapely.geometry import box

from apps.catalog.rainfall_zonal import (
    LEVEL_ORDER,
    build_overlaps,
    climatology_baseline,
    compute_direct_levels,
    compute_hierarchy,
    verify_rows,
    zonal_sums,
)

# Raster 4x4 de 1 grado, esquina superior izquierda (0, 4); valor = fila*4 + col + 1
TRANSFORM = from_origin(0, 4, 1, 1)
H = W = 4
DAILY = (np.arange(16, dtype=float) + 1.0)


def _mean(geom, values=DAILY):
    ov = build_overlaps([geom], TRANSFORM, H, W)
    num, den, _ = zonal_sums(ov, values)
    return num[0] / den[0]


def test_media_ponderada_por_area_de_interseccion():
    # piezas: (r3,c0)=0.25 deg2 val 13; (r3,c1)=0.5 val 14; (r2,c0)=0.25 val 9; (r2,c1)=0.5 val 10
    esperado = (0.25 * 13 + 0.5 * 14 + 0.25 * 9 + 0.5 * 10) / 1.5
    assert _mean(box(0.5, 0.5, 2, 1.5)) == pytest.approx(esperado, rel=1e-3)


def test_poligono_menor_que_una_celda_toma_el_valor_de_su_celda():
    # un N2 diminuto dentro de la celda (r0,c3) = 4
    assert _mean(box(3.2, 3.3, 3.4, 3.5)) == pytest.approx(4.0)


def test_nodata_se_excluye_y_cero_es_medida():
    vals = DAILY.copy()
    vals[3] = np.nan  # celda (r0,c3)
    vals[2] = 0.0  # celda (r0,c2): cero medido
    geom = box(2, 3, 4, 4)  # cubre (r0,c2) y (r0,c3)
    ov = build_overlaps([geom], TRANSFORM, H, W)
    num, den, cnt = zonal_sums(ov, vals)
    assert cnt[0] == 1 and num[0] / den[0] == 0.0
    assert den[0] == pytest.approx(ov.total_km2[0] / 2, rel=1e-6)


def _arbol():
    n2 = {"a": box(0, 0, 1, 2), "b": box(1, 0, 2, 2), "c": box(2, 0, 3, 2), "d": box(3, 0, 4, 2)}
    levels = {
        "n2": (list(n2), ["P1", "P1", "P2", "P2"]),
        "n1_5": (["P1", "P2"], ["N", "N"]),
        "n1": (["N"], ["R"]),
        "region": (["R"], ["M"]),
        "macro": (["M"], [None]),
    }
    return n2, levels


def test_padre_es_agregacion_de_hijos_y_coincide_con_la_media_de_la_union():
    n2, levels = _arbol()
    ov = build_overlaps(list(n2.values()), TRANSFORM, H, W)
    base = np.array([1.0, 2.0, 3.0, np.nan])
    res = compute_hierarchy(levels, ov, DAILY, base, min_valid_area_pct=50.0)
    assert verify_rows(res) == []
    assert [len(res[n]) for n in ("n2", "n1_5", "n1", "region", "macro")] == [4, 2, 1, 1, 1]
    union = shapely.union_all(list(n2.values()))
    # la regla exacta es la de los hijos; contra la unión medida de una vez solo difiere el coseno de la latitud
    assert res["macro"][0]["value_mm"] == pytest.approx(_mean(union), rel=2e-3)
    assert res["macro"][0]["area_km2"] == pytest.approx(sum(r["area_km2"] for r in res["n2"]), rel=1e-12)
    # P1 = media ponderada de a y b exactamente
    a, b = res["n2"][0], res["n2"][1]
    wa, wb = a["valid_area_pct"] * a["area_km2"], b["valid_area_pct"] * b["area_km2"]
    assert res["n1_5"][0]["value_mm"] == pytest.approx((wa * a["value_mm"] + wb * b["value_mm"]) / (wa + wb), rel=1e-12)
    # d no tiene baseline: P2 usa solo c y se marca parcial; el macro tambien
    assert res["n1_5"][1]["baseline"] == pytest.approx(3.0)
    assert res["n1_5"][1]["quality"] == "BASELINE_PARCIAL"
    assert res["n1_5"][0]["quality"] == "VALID"
    assert res["n1_5"][0]["anomaly"] == pytest.approx(res["n1_5"][0]["value_mm"] - res["n1_5"][0]["baseline"])
    assert res["n1_5"][0]["percentile"] is None


def test_nodo_bajo_cobertura_minima_no_se_publica_ni_aporta_al_padre():
    n2 = {"dentro": box(0, 0, 1, 1), "borde": box(3.9, 0, 4.9, 1)}  # "borde": solo 10 % dentro del raster
    levels = {
        "n2": (list(n2), ["P", "P"]),
        "n1_5": (["P"], ["N"]), "n1": (["N"], ["R"]), "region": (["R"], ["M"]), "macro": (["M"], [None]),
    }
    ov = build_overlaps(list(n2.values()), TRANSFORM, H, W)
    res = compute_hierarchy(levels, ov, DAILY, np.full(2, np.nan), min_valid_area_pct=50.0)
    borde = res["n2"][1]
    assert borde["value_mm"] is None and borde["missing_reason"] == "MUESTRA_INSUFICIENTE"
    assert 0 < borde["n_cells"] or borde["valid_area_pct"] == 0.0
    # el padre solo ve el hijo publicado; su cobertura es area_dentro / (area_dentro + area_borde) = 55 %
    assert res["n1_5"][0]["value_mm"] == pytest.approx(res["n2"][0]["value_mm"])
    assert res["n1_5"][0]["valid_area_pct"] == pytest.approx(
        100 * res["n2"][0]["area_km2"] / (res["n2"][0]["area_km2"] + borde["area_km2"]))
    assert verify_rows(res) == []


def test_fuera_del_raster_es_sin_dato_no_cero():
    ov = build_overlaps([box(10, 10, 11, 11)], TRANSFORM, H, W)
    levels = {"n2": (["x"], ["P"]), "n1_5": (["P"], ["N"]), "n1": (["N"], ["R"]),
              "region": (["R"], ["M"]), "macro": (["M"], [None])}
    res = compute_hierarchy(levels, ov, DAILY, np.array([np.nan]))
    for nivel in ("n2", "n1_5", "n1", "region", "macro"):
        assert res[nivel][0]["value_mm"] is None
        assert res[nivel][0]["missing_reason"] == "FUERA_DE_COBERTURA"


def test_verify_rows_detecta_invariantes_invalidos():
    n2, levels = _arbol()
    ov = build_overlaps(list(n2.values()), TRANSFORM, H, W)
    res = compute_hierarchy(levels, ov, DAILY, np.array([1.0, 1.0, 1.0, 1.0]))
    res["n1_5"][0]["value_mm"] = -1.0
    assert any("n1_5/P1" in p for p in verify_rows(res))
    res["n1_5"][0]["value_mm"] = 1.0
    res["nacional"] = [{"node_id": "OTRO", "parent_node_id": None, "area_km2": 10.0, "valid_area_pct": 100.0, "value_mm": 1.0, "baseline": 1.0}]
    assert any("PERU" in p for p in verify_rows(res))


def test_calculo_directo_por_nivel_incluye_nacional():
    n2, levels = _arbol()
    levels["nacional"] = (["PERU"], [None])
    union = shapely.union_all(list(n2.values()))
    geoms = {
        "n2": list(n2.values()),
        "n1_5": [box(0, 0, 2, 2), box(2, 0, 4, 2)],
        "n1": [union],
        "region": [union],
        "macro": [union],
        "nacional": [union],
    }
    ov_by_level = {lvl: build_overlaps(gs, TRANSFORM, H, W) for lvl, gs in geoms.items()}
    base_by_level = {lvl: np.full(len(gs), 2.0) for lvl, gs in geoms.items()}
    res = compute_direct_levels(levels, ov_by_level, DAILY, base_by_level, min_valid_area_pct=50.0)
    assert verify_rows(res) == []
    assert [len(res[n]) for n in LEVEL_ORDER] == [4, 2, 1, 1, 1, 1]
    assert res["nacional"][0]["level"] == "t2-nacional"
    assert res["nacional"][0]["node_id"] == "PERU"
    assert res["nacional"][0]["value_mm"] == pytest.approx(_mean(union), rel=1e-12)


def test_baseline_climatologica_mediana_incluye_ceros_y_exige_cobertura():
    ov = build_overlaps([box(0, 3, 1, 4), box(3.9, 3, 5.9, 4)], TRANSFORM, H, W)  # 2.º casi fuera
    bands = np.stack([np.zeros(16), np.full(16, 2.0), np.full(16, 10.0)], axis=1)
    base, used = climatology_baseline(ov, bands, min_valid_area_pct=50.0)
    assert base[0] == 2.0 and used[0] == 3  # mediana de 0,2,10 (el cero cuenta)
    assert math.isnan(base[1]) and used[1] == 0
    mean, _ = climatology_baseline(ov, bands, min_valid_area_pct=50.0, statistic="mean")
    assert mean[0] == pytest.approx(4.0)
