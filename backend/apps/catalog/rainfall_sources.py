"""Supported rainfall source families and comparability rules.

The product name is part of the published row contract.  A PISCO baseline and
an operational SENAMHI WCS observation are not silently treated as the same
series; callers must mark that pair as mixed and withhold the relative KPI
until a calibration has been approved.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RainfallSource:
    family: str
    label: str
    same_product_baseline_supported: bool


PISCO = RainfallSource("pisco", "PISCO-SENAMHI", True)
SENAMHI_WCS = RainfallSource("senamhi_wcs", "SENAMHI monitoreo WCS", True)
IMERG = RainfallSource("imerg", "GPM IMERG", True)
CHIRPS = RainfallSource("chirps", "CHIRPS v3.0 diario (UCSB CHC)", True)
CPC = RainfallSource("cpc", "NOAA CPC Global Unified Gauge-Based Precipitation (diario, 0,5°)", True)


def identify_source(product: str) -> RainfallSource:
    normalized = " ".join(str(product or "").strip().upper().replace("_", " ").split())
    # PISCOp-v3.0 is the published product spelling; older manifests and
    # local rows may use PISCO-SENAMHI.  Both belong to the same family.
    if "PISCO" in normalized:
        return PISCO
    if "CHIRPS" in normalized:
        return CHIRPS
    if "CPC" in normalized:
        return CPC
    if "IMERG" in normalized and ("GPM" in normalized or "NASA" in normalized):
        return IMERG
    if "SENAMHI" in normalized and ("WCS" in normalized or "MONITOREO" in normalized):
        return SENAMHI_WCS
    raise ValueError(
        "producto de lluvia no soportado; use PISCO-SENAMHI, "
        "SENAMHI-WCS-monitoreo-precipitacion, GPM-IMERG-Late/Final, CHIRPS-v3.0-daily-sat o CPC-global-unified-gauge-daily."
    )


def validate_product(product: str, field: str = "product") -> RainfallSource:
    try:
        return identify_source(product)
    except ValueError as exc:
        raise ValueError(f"{field}: {exc}") from exc


def is_mixed_product(observed_product: str, baseline_product: str) -> bool:
    observed = validate_product(observed_product, "observed_product")
    baseline = validate_product(baseline_product, "baseline_product")
    return observed_product.strip() != baseline_product.strip() or observed.family != baseline.family
