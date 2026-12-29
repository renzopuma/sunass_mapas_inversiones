"""Pure calculations for the T2 daily-rainfall KPI.

The web layer reads the results of these calculations; it never opens a
raster.  The baseline is a same-product day-of-year climatology.  Keeping the
math here makes the zero/NULL and low-baseline rules testable without PostGIS
or a PISCO file.
"""

from __future__ import annotations

import math
from datetime import date
from statistics import mean, median
from typing import Iterable


DEFAULT_WINDOW_DAYS = 7
DEFAULT_LOW_BASELINE_MM = 0.1
BASELINE_STATISTICS = {"median", "mean"}


def _finite_nonnegative(value: object) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def climatology_day_of_year(observed_date: date) -> int:
    """Return a 1..365 key, mapping Feb 29 to Feb 28 explicitly."""

    if observed_date.month == 2 and observed_date.day == 29:
        return 59
    anchor = date(2001, observed_date.month, observed_date.day)
    return anchor.timetuple().tm_yday


def within_climatology_window(target: date, candidate: date, window_days: int = DEFAULT_WINDOW_DAYS) -> bool:
    """Use a circular non-leap calendar so December and January are adjacent."""

    if window_days < 0 or window_days > 182:
        raise ValueError("window_days debe estar entre 0 y 182")
    target_key = climatology_day_of_year(target)
    candidate_key = climatology_day_of_year(candidate)
    distance = abs(target_key - candidate_key)
    distance = min(distance, 365 - distance)
    return distance <= window_days


def empirical_percentile(value_mm: float, historical_values: Iterable[float]) -> float | None:
    """Return a 0..100 mid-rank percentile, retaining historical zeros."""

    value = _finite_nonnegative(value_mm)
    values = sorted(
        item for raw in historical_values if (item := _finite_nonnegative(raw)) is not None
    )
    if value is None or not values:
        return None
    less = sum(item < value for item in values)
    equal = sum(item == value for item in values)
    return 100.0 * (less + (equal / 2.0)) / len(values)


def classify_variation(anomaly_pct: float | None, low_baseline: bool = False) -> str:
    if low_baseline:
        return "base_baja"
    if anomaly_pct is None:
        return "no_calculable"
    if anomaly_pct <= -50:
        return "muy_seco"
    if anomaly_pct < -20:
        return "seco"
    if anomaly_pct <= 20:
        return "cerca_historico"
    if anomaly_pct <= 50:
        return "humedo"
    return "muy_humedo"


def calculate_indices(
    value_mm: float | None,
    historical_values: Iterable[float],
    *,
    statistic: str = "median",
    low_baseline_threshold_mm: float = DEFAULT_LOW_BASELINE_MM,
) -> dict[str, float | str | None]:
    """Calculate the published KPI values for one territorial unit.

    ``anomaly`` is the absolute difference in mm/day. ``anomaly_pct`` is the
    main KPI and is deliberately NULL when the baseline is at or below the
    low-baseline threshold. A measured zero therefore remains a measured zero
    and can still have a negative absolute anomaly.
    """

    if statistic not in BASELINE_STATISTICS:
        raise ValueError(f"statistic debe ser uno de {sorted(BASELINE_STATISTICS)}")
    if low_baseline_threshold_mm < 0:
        raise ValueError("low_baseline_threshold_mm no puede ser negativo")

    values = [
        item
        for raw in historical_values
        if (item := _finite_nonnegative(raw)) is not None
    ]
    value = _finite_nonnegative(value_mm)
    baseline = None
    if values:
        baseline = median(values) if statistic == "median" else mean(values)

    if value is None:
        return {
            "value_mm": None,
            "baseline": baseline,
            "anomaly": None,
            "anomaly_pct": None,
            "ratio": None,
            "percentile": None,
            "classification": "sin_dato",
            "quality": "SIN_DATO",
        }

    if baseline is None:
        return {
            "value_mm": value,
            "baseline": None,
            "anomaly": None,
            "anomaly_pct": None,
            "ratio": None,
            "percentile": None,
            "classification": "no_calculable",
            "quality": "SIN_HISTORICO",
        }

    anomaly = value - baseline
    low_baseline = baseline <= low_baseline_threshold_mm
    anomaly_pct = None if low_baseline else (100.0 * anomaly / baseline)
    ratio = None if low_baseline else (value / baseline)
    return {
        "value_mm": value,
        "baseline": baseline,
        "anomaly": anomaly,
        "anomaly_pct": anomaly_pct,
        "ratio": ratio,
        "percentile": empirical_percentile(value, values),
        "classification": classify_variation(anomaly_pct, low_baseline),
        "quality": "BAJO_BASELINE" if low_baseline else "VALID",
    }


def variation_indices(
    value_mm: float | None,
    baseline: float | None,
    *,
    low_baseline_threshold_mm: float = DEFAULT_LOW_BASELINE_MM,
) -> dict[str, float | str | None]:
    """Variación frente a una baseline ya calculada (mismas reglas que ``calculate_indices``).

    Se usa cuando la baseline de un nodo sale de la agregación jerárquica y no de una serie
    histórica propia; por eso ``percentile`` (no agregable) no se calcula aquí.
    """

    value = _finite_nonnegative(value_mm)
    base = _finite_nonnegative(baseline)
    if value is None:
        return {"anomaly": None, "anomaly_pct": None, "ratio": None,
                "classification": "sin_dato", "quality": "SIN_DATO"}
    if base is None:
        return {"anomaly": None, "anomaly_pct": None, "ratio": None,
                "classification": "no_calculable", "quality": "SIN_HISTORICO"}
    anomaly = value - base
    low = base <= low_baseline_threshold_mm
    pct = None if low else 100.0 * anomaly / base
    return {
        "anomaly": anomaly,
        "anomaly_pct": pct,
        "ratio": None if low else value / base,
        "classification": classify_variation(pct, low),
        "quality": "BAJO_BASELINE" if low else "VALID",
    }
