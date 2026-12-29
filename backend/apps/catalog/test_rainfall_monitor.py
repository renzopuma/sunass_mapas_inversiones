"""Monitor de lluvia (acumulados, percentil, SPI empírico, clases, jerarquía) sin base de datos."""

from datetime import date, timedelta
from statistics import NormalDist

import numpy as np
import pytest
from rasterio.transform import from_origin
from shapely.geometry import box

from apps.catalog.rainfall_monitor import (
    alert_state,
    anchor_for,
    classify,
    distribution_stats,
    monitor_hierarchy,
    norm_ppf,
    window_samples,
)
from apps.catalog.rainfall_zonal import build_overlaps, verify_rows

TRANSFORM = from_origin(0, 4, 1, 1)
OBS = date(2026, 3, 10)


def _stack(first_year=2020, last_year=2025, before=36, after=7, fn=None):
    """Pila (T, 4, 4) cuyo valor diario es ``fn(fecha)`` en todas las celdas (por defecto 1 mm)."""
    fn = fn or (lambda d: 1.0)
    dates = []
    for y in range(first_year, last_year + 1):
        a = anchor_for(y, OBS)
        dates += [a + timedelta(days=k) for k in range(-before, after + 1)]
    dates += [OBS - timedelta(days=k) for k in range(0, before - after + 1)]
    dates = sorted(set(dates))
    data = np.stack([np.full((4, 4), fn(d), dtype="float32") for d in dates])
    return data, dates


def test_norm_ppf_coincide_con_la_normal_estandar():
    p = np.array([0.001, 0.02, 0.1, 0.5, 0.9, 0.975, 0.999])
    ref = np.array([NormalDist().inv_cdf(x) for x in p])
    assert np.allclose(norm_ppf(p), ref, atol=1e-7)
    assert np.isnan(norm_ppf(np.array([0.0, 1.0, np.nan]))).all()


def test_acumulado_suma_k_dias_y_excluye_el_anio_observado():
    data, dates = _stack()
    obs, samples, ends = window_samples(data, dates, OBS, 7)
    assert np.allclose(obs, 7.0)  # 7 días de 1 mm
    assert samples.shape == (16, 6 * 15)  # 2020..2025, desfases -7..+7
    assert np.allclose(samples, 7.0) and all(e.year != 2026 for e in ends)
    obs1, s1, _ = window_samples(data, dates, OBS, 1)
    assert np.allclose(obs1, 1.0) and np.allclose(s1, 1.0)


def test_dia_faltante_hace_nan_el_acumulado_y_no_cero():
    data, dates = _stack()
    data[dates.index(OBS - timedelta(days=2))][0, 0] = np.nan
    obs, _, _ = window_samples(data, dates, OBS, 7)
    assert np.isnan(obs[0]) and obs[1] == 7.0
    obs1, _, _ = window_samples(data, dates, OBS, 1)  # el día observado sigue completo
    assert obs1[0] == 1.0


def test_pila_sin_los_dias_pedidos_falla():
    data, dates = _stack(before=5)
    with pytest.raises(ValueError):
        window_samples(data, dates, OBS, 30)


def test_29_febrero_se_trata_como_28():
    assert anchor_for(2023, date(2024, 2, 29)) == date(2023, 2, 28)


def test_percentil_rango_medio_y_spi():
    series = np.array([[0.0, 0.0, 0.0, 10.0, 20.0, 30.0]])
    st = distribution_stats(series, np.array([0.0]), expected_samples=6)
    assert st["percentile"][0] == pytest.approx(100 * (0 + 3 / 2) / 6)
    hi = distribution_stats(series, np.array([100.0]), expected_samples=6)
    assert hi["percentile"][0] == 100.0
    assert hi["zscore"][0] == pytest.approx(NormalDist().inv_cdf(1 - 0.5 / 6), abs=1e-6)  # máximo que resuelven 6 muestras
    few = distribution_stats(series, np.array([5.0]), expected_samples=100)  # < 50 % de muestras
    assert np.isnan(few["percentile"][0]) and np.isnan(few["zscore"][0])


@pytest.mark.parametrize("value,base,z,k,esperado", [
    (None, 5.0, 0.0, 7, "sin_dato"),
    (10.0, None, 0.0, 7, "no_calculable"),
    (40.0, 10.0, 2.2, 7, "lluvia_extrema"),
    (40.0, 10.0, 1.6, 7, "lluvia_intensa"),
    (3.0, 0.5, 1.9, 7, "humedo"),          # SPI alto pero bajo el piso de 1 mm/día: no es lluvia intensa
    (12.0, 10.0, 1.2, 7, "humedo"),
    (10.0, 10.0, 0.0, 7, "normal"),
    (2.0, 20.0, -1.2, 15, "sequia_moderada"),
    (1.0, 20.0, -1.7, 15, "sequia_severa"),
    (0.0, 20.0, -2.4, 30, "sequia_extrema"),
    (0.0, 1.0, -2.4, 30, "estacion_seca"),  # climatología casi seca: sin lluvia es lo normal
    (0.0, 0.0, 0.0, 30, "estacion_seca"),
])
def test_clasificacion_con_umbrales_documentados(value, base, z, k, esperado):
    assert classify(value, base, z, k) == esperado


def test_estado_resumen_prioriza_lluvia_luego_sequia():
    assert alert_state({7: "normal", 15: "lluvia_intensa", 30: "sequia_severa"}) == "lluvia_intensa"
    assert alert_state({7: "normal", 15: "sequia_moderada", 30: "sequia_severa"}) == "sequia_severa"
    assert alert_state({7: "estacion_seca", 15: "normal"}) == "normal"
    assert alert_state({7: "sin_dato"}) == "sin_dato"


def _arbol():
    """Mismo árbol que ``test_rainfall_zonal``: 4 N2 en franjas, 2 N1.5, 1 N1, 1 región, 1 macro."""
    n2 = [(k, p, box(x, 0, x + 1, 2)) for k, p, x in (("a", "P1", 0), ("b", "P1", 1), ("c", "P2", 2), ("d", "P2", 3))]
    levels = {
        "n2": ([k for k, _, _ in n2], [p for _, p, _ in n2]),
        "n1_5": (["P1", "P2"], ["N", "N"]),
        "n1": (["N"], ["R"]),
        "region": (["R"], ["M"]),
        "macro": (["M"], [None]),
    }
    return levels, build_overlaps([g for _, _, g in n2], TRANSFORM, 4, 4)


def _datos_variables(rng=np.random.default_rng(7)):
    """Pila donde las celdas de la mitad derecha (franjas c, d) llueven 6x más el año observado."""
    data, dates = _stack(fn=lambda d: 1.0)
    for t, d in enumerate(dates):
        data[t] = rng.gamma(2.0, 1.0, size=(4, 4)).astype("float32")
        if d.year == 2026:
            data[t][:, 2:] *= 6.0
    return data, dates


def test_jerarquia_padre_es_media_ponderada_y_clasifica_lluvia_intensa():
    levels, ov = _arbol()
    data, dates = _datos_variables()
    obs, samples, ends = window_samples(data, dates, OBS, 7)
    res = monitor_hierarchy(levels, ov, obs, samples, 7, expected_samples=len(ends))
    assert verify_rows(res) == []
    n2 = {r["node_id"]: r for r in res["n2"]}
    assert n2["c"]["percentile"] > 95 and n2["c"]["classification"] in {"lluvia_extrema", "lluvia_intensa"}
    assert n2["c"]["zscore"] > 2.0 and n2["d"]["zscore"] > 2.0
    assert n2["a"]["classification"] in {"normal", "humedo", "sequia_moderada", "sequia_severa", "sequia_extrema",
                                         "lluvia_intensa", "lluvia_extrema"}
    for nivel in ("n1_5", "n1", "region", "macro"):
        assert all(r["percentile"] is not None and r["zscore"] is not None for r in res[nivel])
    macro = res["macro"][0]
    assert macro["value_mm"] == pytest.approx(np.mean([n2[k]["value_mm"] for k in "abcd"]), rel=1e-9)
    # el percentil del padre sale de su propia serie areal, no del promedio de percentiles de los hijos
    assert macro["percentile"] != pytest.approx(np.mean([n2[k]["percentile"] for k in "abcd"]))


def test_percentil_del_padre_se_calcula_con_la_serie_suma_de_los_hijos():
    levels, ov = _arbol()
    data, dates = _datos_variables()
    obs, samples, ends = window_samples(data, dates, OBS, 15)
    res = monitor_hierarchy(levels, ov, obs, samples, 15, expected_samples=len(ends))
    # referencia independiente: serie areal del macro = media simple de las 16 celdas (todas del mismo tamaño)
    filas = slice(8, 16)  # los N2 cubren y in [0, 2] = filas 2 y 3 del raster (celdas 8..15)
    serie = samples[filas].mean(axis=0)
    valor = obs[filas].mean()
    esperado = 100 * ((serie < valor).sum() + (serie == valor).sum() / 2) / len(serie)
    assert res["macro"][0]["percentile"] == pytest.approx(esperado, rel=1e-9)
    assert res["macro"][0]["baseline"] == pytest.approx(serie.mean(), rel=1e-9)


def test_celdas_sin_dato_no_se_vuelven_cero_y_nodo_sin_cobertura_no_se_publica():
    levels, ov = _arbol()
    data, dates = _datos_variables()
    data[:, :, 3] = np.nan  # la columna 3 (franja d) sin dato en toda la pila
    obs, samples, ends = window_samples(data, dates, OBS, 7)
    res = monitor_hierarchy(levels, ov, obs, samples, 7, expected_samples=len(ends))
    d = {r["node_id"]: r for r in res["n2"]}["d"]
    assert d["value_mm"] is None and d["classification"] == "sin_dato" and d["missing_reason"] == "FUERA_DE_COBERTURA"
    assert verify_rows(res) == []
    p2 = {r["node_id"]: r for r in res["n1_5"]}["P2"]  # solo c aporta: padre = c
    c = {r["node_id"]: r for r in res["n2"]}["c"]
    assert p2["value_mm"] == pytest.approx(c["value_mm"], rel=1e-9)
