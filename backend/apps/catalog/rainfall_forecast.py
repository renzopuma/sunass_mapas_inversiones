"""Pronóstico de precipitación por nodo T2 FORMA (ECMWF IFS 0.25° / NOAA GFS 0.25°).

Descarga los horizontes +1d, +3d, +7d y +15d para Perú vía HTTP Range sobre los
índices GRIB2, agrega espacialmente con ``apps.catalog.rainfall_zonal`` y cruza
contra la baseline diaria observada de CPC escalada al horizonte en días.
"""

from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import rasterio
import requests
from rasterio.transform import Affine
from rasterio.windows import from_bounds, transform as window_transform

from apps.catalog.rainfall_monitor import DRY_EXPECTED_MM_DAY, LOW_BASELINE_MM_DAY, RAIN_FLOOR_MM_DAY
from apps.catalog.rainfall_zonal import Overlaps, compute_hierarchy, verify_rows

PERU_BBOX = (-82.5, -19.5, -67.5, 1.5)  # (min_lon, min_lat, max_lon, max_lat)
HORIZONS_DAYS = (1, 3, 7, 15)
INDEX_BY_HORIZON = {
    1: "rainfall_fcst01d",
    3: "rainfall_fcst03d",
    7: "rainfall_fcst07d",
    15: "rainfall_fcst15d",
}

ECMWF_MODEL_NAME = "ECMWF-IFS-0.25"
GFS_MODEL_NAME = "NOAA-GFS-0.25"
DEFAULT_MODEL_VERSION = "open-data-v1"
DEFAULT_MIN_VALID_AREA_PCT = 50.0


@dataclass
class ForecastGrid:
    """Grilla de pronóstico acumulado para un horizonte sobre la ventana de Perú."""

    horizon_days: int
    array_mm: np.ndarray
    transform: Affine
    height: int
    width: int
    n_bytes: int
    elapsed_s: float
    source_url: str


@dataclass
class ForecastRun:
    """Conjunto de grillas descargadas para una corrida de modelo."""

    model_name: str
    model_version: str
    issue_date: date
    issue_cycle: str
    grids: dict[int, ForecastGrid]
    license_text: str


def classify_forecast(
    value_mm: float | None,
    baseline: float | None,
    anomaly_pct: float | None,
    horizon_days: int,
) -> str:
    """Clasifica el pronóstico usando la taxonomía de severidad de ``rainfall_monitor``."""

    if value_mm is None:
        return "sin_dato"
    if baseline is None:
        return "no_calculable"
    rain_floor = RAIN_FLOOR_MM_DAY * horizon_days
    dry_expected = DRY_EXPECTED_MM_DAY * horizon_days
    low_base = LOW_BASELINE_MM_DAY * horizon_days
    if baseline <= low_base:
        if value_mm >= rain_floor:
            return "base_baja"
        return "estacion_seca"
    if anomaly_pct is None:
        return "no_calculable"
    if anomaly_pct >= 100.0 and value_mm >= rain_floor:
        return "lluvia_extrema"
    if anomaly_pct >= 50.0 and value_mm >= rain_floor:
        return "lluvia_intensa"
    if anomaly_pct > 20.0:
        return "humedo"
    if anomaly_pct <= -75.0:
        return "estacion_seca" if baseline < dry_expected else "sequia_extrema"
    if anomaly_pct <= -50.0:
        return "estacion_seca" if baseline < dry_expected else "sequia_severa"
    if anomaly_pct < -20.0:
        return "estacion_seca" if baseline < dry_expected else "sequia_moderada"
    return "estacion_seca" if baseline < dry_expected else "normal"


def compute_forecast_hierarchy(
    levels: dict[str, tuple[list[str], list[str | None]]],
    n2_overlaps: Overlaps | dict[str, Overlaps],
    grid_mm: np.ndarray,
    n2_baseline_1d: np.ndarray | dict[str, np.ndarray],
    horizon_days: int,
    *,
    min_valid_area_pct: float = DEFAULT_MIN_VALID_AREA_PCT,
) -> dict[str, list[dict]]:
    """Calcula el pronóstico (+horizon_days) en toda la jerarquía T2.

    Si ``n2_overlaps`` es un ``dict[str, Overlaps]``, calcula cada nivel directamente contra su propia
    geometría usando la baseline diaria observada de ese mismo nivel escalada por ``horizon_days``.
    Se calculan ``anomaly``, ``anomaly_pct``, ``ratio`` y ``classification`` con
    ``mixed_product=True`` explícito en las filas resultantes.
    """

    if horizon_days not in INDEX_BY_HORIZON:
        raise ValueError(f"Horizonte no soportado: {horizon_days}. Válidos: {HORIZONS_DAYS}")

    flat_mm = np.asarray(grid_mm, dtype=np.float64).ravel()
    if isinstance(n2_baseline_1d, dict):
        scaled_base: np.ndarray | dict[str, np.ndarray] = {
            lvl: np.asarray(arr, dtype=np.float64) * float(horizon_days)
            for lvl, arr in n2_baseline_1d.items()
        }
    else:
        scaled_base = np.asarray(n2_baseline_1d, dtype=np.float64) * float(horizon_days)
    result = compute_hierarchy(
        levels,
        n2_overlaps,
        flat_mm,
        scaled_base,
        min_valid_area_pct=min_valid_area_pct,
        low_baseline_threshold_mm=LOW_BASELINE_MM_DAY * horizon_days,
        mixed_product=False,
    )
    index_code = INDEX_BY_HORIZON[horizon_days]
    for rows in result.values():
        for row in rows:
            row["classification"] = classify_forecast(
                row["value_mm"],
                row["baseline"],
                row["anomaly_pct"],
                horizon_days,
            )
            row["mixed_product"] = True
            row["horizon_days"] = horizon_days
            row["index_code"] = index_code

    problems = verify_rows(result)
    if problems:
        raise RuntimeError(f"Inconsistencia jerárquica en +{horizon_days}d: {problems[:5]}")
    return result


def read_peru_window_mm(grib_path: Path, scale_to_mm: float) -> tuple[np.ndarray, Affine, int, int]:
    """Lee la ventana de Perú del GRIB2 y devuelve ``(array_2d_mm, transform, height, width)``."""

    with rasterio.open(grib_path) as ds:
        win = from_bounds(*PERU_BBOX, transform=ds.transform)
        win = win.round_offsets().round_lengths()
        arr = ds.read(1, window=win).astype(np.float64)
        if ds.nodata is not None:
            arr = np.where(arr == ds.nodata, np.nan, arr)
        arr = np.where(np.isfinite(arr), np.maximum(arr * scale_to_mm, 0.0), np.nan)
        tf = window_transform(win, ds.transform)
        return arr, tf, arr.shape[0], arr.shape[1]


def fetch_ecmwf_tp_step(run_date: str, run_hour: str, step_h: int, out_path: Path) -> tuple[int, float, str]:
    """Descarga solo el mensaje GRIB2 de precipitación total (tp) vía .index + HTTP Range."""

    t0 = time.perf_counter()
    base = f"https://data.ecmwf.int/forecasts/{run_date}/{run_hour}z/ifs/0p25/oper"
    stem = f"{run_date}{run_hour}0000-{step_h}h-oper-fc"
    idx_url = f"{base}/{stem}.index"
    r_idx = requests.get(idx_url, timeout=25)
    r_idx.raise_for_status()

    tp_entry = None
    for line in r_idx.text.splitlines():
        row = json.loads(line)
        if row.get("param") == "tp":
            tp_entry = row
            break
    if tp_entry is None:
        raise RuntimeError(f"No se encontró param='tp' en {idx_url}")

    offset = int(tp_entry["_offset"])
    length = int(tp_entry["_length"])
    grib_url = f"{base}/{stem}.grib2"
    r_grib = requests.get(
        grib_url,
        headers={"Range": f"bytes={offset}-{offset + length - 1}"},
        timeout=45,
    )
    r_grib.raise_for_status()
    out_path.write_bytes(r_grib.content)
    return len(r_grib.content), time.perf_counter() - t0, grib_url


def _fetch_gfs_apcp_message(run_date: str, run_hour: str, fhr: int, out_path: Path) -> tuple[int, float, str]:
    """Descarga el mensaje APCP de NOAA GFS 0.25° para una hora de pronóstico ``fhr``."""

    t0 = time.perf_counter()
    base = f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/gfs.{run_date}/{run_hour}/atmos"
    stem = f"gfs.t{run_hour}z.pgrb2.0p25.f{fhr:03d}"
    r_idx = requests.get(f"{base}/{stem}.idx", timeout=25)
    r_idx.raise_for_status()

    lines = r_idx.text.splitlines()
    # Preferimos acumulado desde 0 ("0-X day acc fcst" o "0-X hour acc fcst"); si no existe, el primer APCP
    candidates: list[tuple[int, int | None, str]] = []
    for i, line in enumerate(lines):
        if ":APCP:surface:" in line:
            parts = line.split(":")
            start_byte = int(parts[1])
            end_byte = int(lines[i + 1].split(":")[1]) - 1 if i + 1 < len(lines) else None
            candidates.append((start_byte, end_byte, line))
    if not candidates:
        raise RuntimeError(f"No se encontró :APCP:surface: en {stem}.idx")

    chosen = next(
        (c for c in candidates if ":0-" in c[2]),
        candidates[0],
    )
    start_byte, end_byte, _ = chosen
    range_hdr = f"bytes={start_byte}-{end_byte}" if end_byte is not None else f"bytes={start_byte}-"
    grib_url = f"{base}/{stem}"
    r_grib = requests.get(grib_url, headers={"Range": range_hdr}, timeout=45)
    r_grib.raise_for_status()
    out_path.write_bytes(r_grib.content)
    return len(r_grib.content), time.perf_counter() - t0, grib_url


def _candidate_runs(now_utc: datetime | None = None) -> list[tuple[date, str]]:
    now = now_utc or datetime.now(timezone.utc)
    today = now.date()
    yesterday = today - timedelta(days=1)
    return [(today, "00"), (yesterday, "12"), (yesterday, "00")]


def download_ecmwf_run(horizons: tuple[int, ...] = HORIZONS_DAYS) -> ForecastRun:
    """Descarga los horizontes solicitados desde ECMWF IFS Open Data 0.25°."""

    last_exc: Exception | None = None
    with tempfile.TemporaryDirectory(prefix="rain_fc_ecmwf_") as tmpdir:
        tmp = Path(tmpdir)
        for run_dt, run_hour in _candidate_runs():
            run_str = run_dt.strftime("%Y%m%d")
            try:
                grids: dict[int, ForecastGrid] = {}
                for days in horizons:
                    step_h = days * 24
                    grib_path = tmp / f"ecmwf_tp_{step_h}h.grib2"
                    nbytes, elapsed, url = fetch_ecmwf_tp_step(run_str, run_hour, step_h, grib_path)
                    arr, tf, h, w = read_peru_window_mm(grib_path, scale_to_mm=1000.0)
                    grids[days] = ForecastGrid(
                        horizon_days=days,
                        array_mm=arr,
                        transform=tf,
                        height=h,
                        width=w,
                        n_bytes=nbytes,
                        elapsed_s=elapsed,
                        source_url=url,
                    )
                return ForecastRun(
                    model_name=ECMWF_MODEL_NAME,
                    model_version=DEFAULT_MODEL_VERSION,
                    issue_date=run_dt,
                    issue_cycle=f"{run_hour}Z",
                    grids=grids,
                    license_text="CC BY 4.0 ECMWF Open Data (IFS 0.25 deg)",
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
    raise RuntimeError(f"No se pudo descargar corrida ECMWF IFS 0.25°: {last_exc}") from last_exc


def download_gfs_run(horizons: tuple[int, ...] = HORIZONS_DAYS) -> ForecastRun:
    """Descarga los horizontes solicitados desde NOAA GFS 0.25° (S3 open data)."""

    last_exc: Exception | None = None
    with tempfile.TemporaryDirectory(prefix="rain_fc_gfs_") as tmpdir:
        tmp = Path(tmpdir)
        for run_dt, run_hour in _candidate_runs():
            run_str = run_dt.strftime("%Y%m%d")
            try:
                grids: dict[int, ForecastGrid] = {}
                for days in horizons:
                    fhr = days * 24
                    grib_path = tmp / f"gfs_apcp_{fhr}h.grib2"
                    nbytes, elapsed, url = _fetch_gfs_apcp_message(run_str, run_hour, fhr, grib_path)
                    arr, tf, h, w = read_peru_window_mm(grib_path, scale_to_mm=1.0)
                    grids[days] = ForecastGrid(
                        horizon_days=days,
                        array_mm=arr,
                        transform=tf,
                        height=h,
                        width=w,
                        n_bytes=nbytes,
                        elapsed_s=elapsed,
                        source_url=url,
                    )
                return ForecastRun(
                    model_name=GFS_MODEL_NAME,
                    model_version=DEFAULT_MODEL_VERSION,
                    issue_date=run_dt,
                    issue_cycle=f"{run_hour}Z",
                    grids=grids,
                    license_text="NOAA NWS GFS Open Data (Public Domain)",
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
    raise RuntimeError(f"No se pudo descargar corrida NOAA GFS 0.25°: {last_exc}") from last_exc


def fetch_forecast_run(source: str = "auto", horizons: tuple[int, ...] = HORIZONS_DAYS) -> ForecastRun:
    """Descarga la corrida de pronóstico según ``source`` (``auto|ecmwf|gfs``)."""

    src = source.lower().strip()
    if src == "ecmwf":
        return download_ecmwf_run(horizons)
    if src == "gfs":
        return download_gfs_run(horizons)
    if src == "auto":
        try:
            return download_ecmwf_run(horizons)
        except Exception:  # noqa: BLE001
            return download_gfs_run(horizons)
    raise ValueError(f"Fuente no válida: {source!r}. Use auto, ecmwf o gfs.")
