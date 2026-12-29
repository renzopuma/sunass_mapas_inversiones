"""Monitoreo de lluvia actual contra su histórico: acumulados 1/7/15/30 días, percentil, SPI empírico y clase.

Sin Django ni PostGIS (solo numpy): el mismo cálculo corre sobre cualquier pila diaria de un producto.

Definiciones (únicas para todo el país; no hay reglas por región ni listas de ids)
-----------------------------------------------------------------------------------
* ``k`` = 1, 7, 15 o 30 días. Valor observado de una celda: suma de los ``k`` días que terminan en la fecha observada
  (NaN si falta algún día). ``k = 1`` es la lluvia del día.
* Muestra climatológica: para cada año base ``y`` (producto y celdas iguales a los observados, año observado excluido) y cada
  desfase ``d`` en ``[-w, +w]`` (``w`` = 7 días), la suma de los ``k`` días que terminan en ``fecha_y + d`` (29-feb = 28-feb).
  Son ``años x (2w+1)`` valores por celda: la climatología "del mismo periodo" con ventana ±7 días.
* Un nodo (N2, N1.5, N1, región, macro) toma la media areal ponderada por área de intersección de las celdas con dato, **por
  cada muestra**; su baseline es la media de esas muestras y su percentil/SPI se calculan sobre su propia serie areal. Como la
  media areal es lineal, el padre es la media ponderada de sus hijos tanto en el valor como en cada muestra.
* ``anomaly`` = valor - baseline (mm en el acumulado); ``anomaly_pct`` = 100 (valor - baseline)/baseline y ``ratio`` = valor /
  baseline, NULL si el baseline es <= ``LOW_BASELINE_MM_DAY * k``.
* ``percentile`` = percentil de rango medio del observado entre las muestras (los ceros históricos cuentan);
  ``zscore`` = SPI empírico = Phi^-1(percentil/100) con el percentil acotado a [0,5/n, 1-0,5/n] (n = muestras; un valor fuera del
  rango histórico da el SPI máximo que la muestra resuelve, p. ej. 2,5 con 90 muestras) y recortado a +-3,5. No ajusta gamma: es
  robusto a la asimetría y a los ceros.

Clases (umbrales de McKee et al. 1993 para el SPI; pisos físicos para no llamar "lluvia intensa" a un milímetro)
-----------------------------------------------------------------------------------------------------------------
``lluvia_extrema`` SPI >= 2,0 y valor >= ``RAIN_FLOOR_MM_DAY * k``; ``lluvia_intensa`` SPI >= 1,5 (mismo piso);
``humedo`` 1,0 <= SPI < 1,5; ``normal`` -1,0 < SPI < 1,0; ``sequia_moderada`` -1,5 < SPI <= -1,0; ``sequia_severa`` -2,0 < SPI <=
-1,5; ``sequia_extrema`` SPI <= -2,0. Las clases de sequía exigen que el baseline sea >= ``DRY_EXPECTED_MM_DAY * k`` (si la
climatología del periodo es casi seca, la falta de lluvia es lo normal: ``estacion_seca``). ``sin_dato`` y ``no_calculable`` no
se convierten en cero.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Sequence

import numpy as np

WINDOWS = (1, 7, 15, 30)
HALF_WINDOW_DAYS = 7
LOW_BASELINE_MM_DAY = 0.1
RAIN_FLOOR_MM_DAY = 1.0
DRY_EXPECTED_MM_DAY = 0.5
MIN_SAMPLE_FRACTION = 0.5
SPI_CLIP = 3.5

INDEX_CODE = {1: "rainfall", 7: "rainfall_acc07d", 15: "rainfall_acc15d", 30: "rainfall_acc30d"}
CLASS_ORDER = ("sequia_extrema", "sequia_severa", "sequia_moderada", "estacion_seca", "normal", "humedo",
               "lluvia_intensa", "lluvia_extrema")
RAIN_CLASSES = {"lluvia_intensa", "lluvia_extrema"}
DROUGHT_CLASSES = {"sequia_moderada", "sequia_severa", "sequia_extrema"}


def anchor_for(year: int, observed: date) -> date:
    day = 28 if (observed.month == 2 and observed.day == 29) else observed.day
    return date(year, observed.month, day)


def norm_ppf(p: np.ndarray) -> np.ndarray:
    """Inversa de la normal estándar (Acklam, error relativo < 1,2e-9), vectorizada."""

    p = np.asarray(p, dtype="float64")
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00)
    out = np.full(p.shape, np.nan)
    ok = np.isfinite(p) & (p > 0) & (p < 1)
    lo, hi = ok & (p < 0.02425), ok & (p > 1 - 0.02425)
    mid = ok & ~lo & ~hi
    q = p[mid] - 0.5
    r = q * q
    out[mid] = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    for mask, sign in ((lo, 1.0), (hi, -1.0)):
        pp = p[mask] if sign > 0 else 1 - p[mask]
        qq = np.sqrt(-2 * np.log(pp))
        val = (((((c[0] * qq + c[1]) * qq + c[2]) * qq + c[3]) * qq + c[4]) * qq + c[5]) / (
            (((d[0] * qq + d[1]) * qq + d[2]) * qq + d[3]) * qq + 1)
        out[mask] = sign * val
    return out


def window_samples(data: np.ndarray, dates: Sequence[date], observed: date, k: int, *,
                   half_window: int = HALF_WINDOW_DAYS) -> tuple[np.ndarray, np.ndarray, list[date]]:
    """Pila diaria ``(T, H, W)`` -> (observado ``(celdas,)``, muestras ``(celdas, S)``, fechas de fin de cada muestra).

    El año observado queda fuera de las muestras. Una suma con algún día faltante (NaN) es NaN.
    """

    index = {d: t for t, d in enumerate(dates)}
    flat = data.reshape(data.shape[0], -1)

    def total(end: date) -> np.ndarray | None:
        ts = [index.get(end - timedelta(days=j)) for j in range(k)]
        if any(t is None for t in ts):
            return None
        block = flat[ts]
        return np.where(np.isnan(block).any(axis=0), np.nan, block.sum(axis=0, dtype="float64"))

    obs = total(observed)
    if obs is None:
        raise ValueError(f"La pila no contiene los {k} días que terminan en {observed}.")
    years = sorted({d.year for d in dates if d.year != observed.year})
    cols, ends = [], []
    for y in years:
        a = anchor_for(y, observed)
        for dlt in range(-half_window, half_window + 1):
            end = a + timedelta(days=dlt)
            s = total(end)
            if s is not None:
                cols.append(s.astype("float32"))
                ends.append(end)
    if not cols:
        return obs, np.zeros((flat.shape[1], 0), dtype="float32"), []
    return obs, np.stack(cols, axis=1), ends


def areal_series(ov, samples: np.ndarray, *, chunk: int = 32) -> tuple[np.ndarray, np.ndarray]:
    """Σ a·v y Σ a (con dato) por nodo y muestra, ``(nodos, S)``, con la geometría ``ov`` (``rainfall_zonal.Overlaps``)."""

    from apps.catalog.rainfall_zonal import zonal_sums

    n, s = ov.n_nodes, samples.shape[1]
    num = np.zeros((n, s), dtype="float64")
    den = np.zeros((n, s), dtype="float64")
    for c0 in range(0, s, chunk):
        a, b, _ = zonal_sums(ov, samples[:, c0:c0 + chunk].astype("float64"))
        num[:, c0:c0 + chunk], den[:, c0:c0 + chunk] = a, b
    return num, den


def roll_up_series(num: np.ndarray, den: np.ndarray, publish: np.ndarray, pos: np.ndarray, n_parent: int
                   ) -> tuple[np.ndarray, np.ndarray]:
    """Suma las series de los hijos publicados en su padre (``pos[i]`` = índice del padre del hijo ``i``)."""

    pn = np.zeros((n_parent, num.shape[1]))
    pd = np.zeros_like(pn)
    keep = np.flatnonzero(publish)
    for c in range(num.shape[1]):
        pn[:, c] = np.bincount(pos[keep], weights=num[keep, c], minlength=n_parent)
        pd[:, c] = np.bincount(pos[keep], weights=den[keep, c], minlength=n_parent)
    return pn, pd


def node_series(num: np.ndarray, den: np.ndarray, area: np.ndarray, min_valid_area_pct: float) -> np.ndarray:
    """Media areal por muestra; NaN si la muestra cubre menos de ``min_valid_area_pct`` del área del nodo."""

    with np.errstate(invalid="ignore", divide="ignore"):
        mean = num / den
        enough = (den > 0) & (den >= area[:, None] * min_valid_area_pct / 100.0 * (1 - 1e-12))
    return np.where(enough, mean, np.nan)


def distribution_stats(series: np.ndarray, value: np.ndarray, *, expected_samples: int) -> dict[str, np.ndarray]:
    """Percentil de rango medio y SPI empírico de ``value`` (n,) contra ``series`` (n, S); NaN si faltan muestras."""

    n_valid = np.isfinite(series).sum(axis=1)
    v = value[:, None]
    with np.errstate(invalid="ignore"):
        less = (series < v).sum(axis=1)
        equal = (series == v).sum(axis=1)
    ok = np.isfinite(value) & (n_valid >= max(1, MIN_SAMPLE_FRACTION * expected_samples))
    pct = np.where(ok, 100.0 * (less + equal / 2.0) / np.maximum(n_valid, 1), np.nan)
    # Posición de gráfico (i - 0,5)/n: un observado fuera del rango histórico no da infinito sino el SPI máximo que la muestra resuelve.
    half = 0.5 / np.maximum(n_valid, 1)
    z = np.clip(norm_ppf(np.clip(pct / 100.0, half, 1 - half)), -SPI_CLIP, SPI_CLIP)
    return {"percentile": pct, "zscore": z, "n_samples": n_valid}


def classify(value: float | None, baseline: float | None, zscore: float | None, k: int) -> str:
    if value is None:
        return "sin_dato"
    if baseline is None or zscore is None or not math.isfinite(zscore):
        return "no_calculable"
    if zscore >= 1.5 and value >= RAIN_FLOOR_MM_DAY * k:
        return "lluvia_extrema" if zscore >= 2.0 else "lluvia_intensa"
    if zscore >= 1.0:
        return "humedo"
    if zscore <= -1.0:
        if baseline < DRY_EXPECTED_MM_DAY * k:
            return "estacion_seca"
        return "sequia_extrema" if zscore <= -2.0 else "sequia_severa" if zscore <= -1.5 else "sequia_moderada"
    return "estacion_seca" if baseline < DRY_EXPECTED_MM_DAY * k else "normal"


def alert_state(classes_by_window: dict[int, str]) -> str:
    """Estado resumen de un nodo para el panel: lluvia intensa si algún acumulado la marca, si no sequía, si no normal."""

    cls = set(classes_by_window.values())
    if cls & RAIN_CLASSES:
        return "lluvia_extrema" if "lluvia_extrema" in cls else "lluvia_intensa"
    if cls & DROUGHT_CLASSES:
        for name in ("sequia_extrema", "sequia_severa", "sequia_moderada"):
            if name in cls:
                return name
    if cls <= {"sin_dato"}:
        return "sin_dato"
    return "normal"


def _monitor_level_rows(
    nivel: str,
    acc,
    series: np.ndarray,
    pub: np.ndarray,
    sin: np.ndarray,
    k: int,
    *,
    expected_samples: int,
    threshold: float,
) -> list[dict]:
    from apps.catalog.rainfall_zonal import rows_for_level

    rows = rows_for_level(f"t2-{nivel}", acc, pub, sin, low_baseline_threshold_mm=threshold)
    with np.errstate(invalid="ignore", divide="ignore"):
        value = np.where(pub, acc.s_val / np.where(acc.a_val > 0, acc.a_val, np.nan), np.nan)
    stats = distribution_stats(series, value, expected_samples=expected_samples)
    for j, r in enumerate(rows):
        if r["value_mm"] is None:
            continue
        z = float(stats["zscore"][j]) if np.isfinite(stats["zscore"][j]) else None
        r["percentile"] = float(stats["percentile"][j]) if np.isfinite(stats["percentile"][j]) else None
        r["zscore"] = z
        r["n_samples"] = int(stats["n_samples"][j])
        r["classification"] = classify(r["value_mm"], r["baseline"], z, k)
    return rows


def monitor_hierarchy(levels: dict, ov, obs: np.ndarray, samples: np.ndarray, k: int, *, expected_samples: int,
                      min_valid_area_pct: float = 50.0) -> dict[str, list[dict]]:
    """Filas por nivel (``n2`` .. ``nacional``) para el acumulado de ``k`` días.

    Si ``ov`` es un ``dict[str, Overlaps]``, calcula cada nivel directamente contra su propia geometría
    (valor, baseline, percentil, SPI y clase sobre la intersección directa del nivel con la grilla).
    Si ``ov`` es un único ``Overlaps`` (N2), mantiene el rollup heredado para compatibilidad.
    """

    from apps.catalog.rainfall_zonal import LEVEL_ORDER, aggregate_up, gate, level_acc

    threshold = LOW_BASELINE_MM_DAY * k
    out: dict[str, list[dict]] = {}

    if isinstance(ov, dict):
        min_samples = max(1, MIN_SAMPLE_FRACTION * expected_samples)
        for nivel in LEVEL_ORDER:
            if nivel not in levels or nivel not in ov:
                continue
            level_ov = ov[nivel]
            num, den = areal_series(level_ov, samples)
            series = node_series(num, den, level_ov.total_km2, min_valid_area_pct)
            enough = np.isfinite(series).sum(axis=1) >= min_samples
            with np.errstate(invalid="ignore"):
                baseline = (
                    np.where(enough, np.nanmean(np.where(np.isfinite(series), series, np.nan), axis=1), np.nan)
                    if series.shape[1]
                    else np.full(level_ov.n_nodes, np.nan)
                )
            acc = level_acc(level_ov, obs, baseline, *levels[nivel])
            pub, sin = gate(acc, min_valid_area_pct)
            out[nivel] = _monitor_level_rows(
                nivel, acc, series, pub, sin, k, expected_samples=expected_samples, threshold=threshold
            )
        return out

    num, den = areal_series(ov, samples)
    series = node_series(num, den, ov.total_km2, min_valid_area_pct)
    enough = np.isfinite(series).sum(axis=1) >= max(1, MIN_SAMPLE_FRACTION * expected_samples)
    with np.errstate(invalid="ignore"):
        baseline = np.where(enough, np.nanmean(np.where(np.isfinite(series), series, np.nan), axis=1), np.nan) \
            if series.shape[1] else np.full(ov.n_nodes, np.nan)
    acc = level_acc(ov, obs, baseline, *levels["n2"])
    prev_pub = None
    present = [nivel for nivel in LEVEL_ORDER if nivel in levels and nivel != "nacional"]
    for i, nivel in enumerate(present):
        if i:
            parent_ids = levels[nivel][0]
            pos_map = {p: j for j, p in enumerate(parent_ids)}
            pos = np.array([pos_map[p] for p in acc.parent], dtype=np.int64)
            num, den = roll_up_series(num, den, prev_pub, pos, len(parent_ids))
            acc = aggregate_up(acc, *levels[nivel])
        pub, sin = gate(acc, min_valid_area_pct)
        series = node_series(num, den, acc.area, min_valid_area_pct)
        out[nivel] = _monitor_level_rows(
            nivel, acc, series, pub, sin, k, expected_samples=expected_samples, threshold=threshold
        )
        prev_pub = pub
    return out
