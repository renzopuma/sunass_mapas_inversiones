"""Asigna la lluvia de un raster local a los nodos FORMA (``t2_nodo``) y la agrega hacia arriba.

Lee los N2 de una versión ``t2-forma-*`` (geometrías originales, sin simplificar), calcula por geolocalización
la media areal de cada N2 (ponderada por el área de intersección con las celdas) y sube la regla de
``apps.catalog.rainfall_zonal`` a N1.5, N1, región y macro. Guarda ``TerritorialRainfallDaily`` (upsert idempotente)
y vuelve a leerla de la base para comprobar padre = agregación de hijos. Nunca descarga datos ni inventa filas.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import shapely
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from rasterio.transform import Affine

from apps.catalog.models import SourceAsset, T2Version, TerritorialRainfallDaily
from apps.catalog.rainfall import DEFAULT_LOW_BASELINE_MM, DEFAULT_WINDOW_DAYS, within_climatology_window
from apps.catalog.rainfall_sources import is_mixed_product, validate_product
from apps.catalog.rainfall_zonal import (
    LEVEL_ORDER,
    RAINFALL_DAILY_UNIQUE_FIELDS as UNIQUE_FIELDS,
    SAMPLING_MODES,
    build_overlaps,
    climatology_baseline,
    compute_direct_levels,
    load_t2_levels_and_geoms,
    verify_rows,
    verify_stored_rainfall as verify_stored,
)

DATE_IN_NAME = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
RASTER_SUFFIXES = {".tif", ".tiff", ".nc", ".nc4", ".netcdf"}
MODEL_FIELDS = ["parent_node_id", "source_asset", "value_mm", "baseline", "anomaly", "anomaly_pct", "ratio",
                "percentile", "classification", "valid_area_pct", "n_cells", "quality", "missing_reason",
                "data_as_of", "formula_version", "baseline_start", "baseline_end", "baseline_window_days",
                "baseline_statistic", "low_baseline_threshold_mm", "baseline_product", "mixed_product", "area_km2"]


def _parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError(f"{name} debe tener formato YYYY-MM-DD.") from exc


def _open(path: Path, variable: str):
    if path.suffix.lower() in {".nc", ".nc4", ".netcdf"}:
        return rasterio.open(f'NETCDF:"{path}":{variable}')
    return rasterio.open(path)


def _check_grid(ds: Any, label: str) -> None:
    if ds.count < 1 or ds.width < 1 or ds.height < 1:
        raise CommandError(f"{label}: raster vacío o sin bandas.")
    if ds.crs is None or ds.crs.to_epsg() != 4326:
        raise CommandError(f"{label}: CRS inválido; se requiere EPSG:4326.")
    if ds.transform.a <= 0 or ds.transform.e >= 0 or abs(ds.transform.b) > 0 or abs(ds.transform.d) > 0:
        raise CommandError(f"{label}: se espera una grilla norte-arriba sin rotación.")


def _same_grid(a: Any, b: Any, label: str) -> None:
    if a.width != b.width or a.height != b.height or not np.allclose(tuple(a.transform), tuple(b.transform), atol=1e-9):
        raise CommandError(f"{label}: no coincide con la grilla del raster diario.")


def _read(ds: Any, indexes: list[int], nodata: float | None, label: str) -> np.ndarray:
    """Devuelve ``(celdas, bandas)`` float64 con NaN donde no hay dato; un valor negativo es un error."""

    arr = ds.read(indexes, masked=False).astype("float64", copy=False).reshape(len(indexes), -1).T
    bad = ~np.isfinite(arr)
    if nodata is not None:
        bad |= arr == nodata
    arr = np.where(bad, np.nan, arr)
    if np.any(arr[~bad] < 0):
        raise CommandError(f"{label}: valores de lluvia negativos (¿nodata sin declarar? use --nodata).")
    return arr


class Command(BaseCommand):
    help = "Asigna lluvia (raster local) a los nodos FORMA y la agrega N2 -> N1.5 -> N1 -> región -> macro."

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")  # --version ya lo usa Django; aquí es la versión T2
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, p):
        p.add_argument("--version", required=True, help="Versión T2 FORMA (t2_version.id), p. ej. t2-forma-189dcb298cf6170c.")
        p.add_argument("--daily-raster", type=Path, required=True)
        p.add_argument("--daily-band", type=int, default=1)
        p.add_argument("--daily-variable", default="precipitation")
        p.add_argument("--observed-date", required=True)
        p.add_argument("--historical-raster", type=Path, help="GeoTIFF/NetCDF multibanda o directorio con YYYY-MM-DD en el nombre.")
        p.add_argument("--historical-variable", default="precipitation")
        p.add_argument("--historical-start-date", help="Fecha de la banda 1 del histórico multibanda (una banda por día).")
        p.add_argument("--historical-dates-file", type=Path, help="JSON con la lista de fechas, una por banda.")
        p.add_argument("--product", required=True)
        p.add_argument("--product-version", required=True)
        p.add_argument("--baseline-product", help="Producto del histórico (por defecto el mismo; si difiere se retiene la variación %%).")
        p.add_argument("--formula-version", default="t2-rain-forma/v1")
        p.add_argument("--aggregation-scope", default="T2_FORMA_AREA_WEIGHTED")
        p.add_argument("--source-asset-id", type=int)
        p.add_argument("--nodata", type=float)
        p.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
        p.add_argument("--baseline-statistic", choices=("median", "mean"), default="median")
        p.add_argument("--low-baseline-mm", type=float, default=DEFAULT_LOW_BASELINE_MM)
        p.add_argument("--min-valid-area-pct", type=float, default=50.0)
        p.add_argument(
            "--n2-sampling",
            choices=SAMPLING_MODES,
            default="areal",
            help="Modo de muestreo espacial para N2: 'areal' (media ponderada por área, por defecto), "
                 "'centroid' (celda del punto representativo) o 'max' (máximo de celdas superpuestas).",
        )
        p.add_argument("--data-as-of")
        p.add_argument("--dry-run", action="store_true", help="Calcula y verifica en memoria; no escribe en la base.")

    # --- entradas -----------------------------------------------------------------------------------------
    def _levels_and_geoms(self, version: str):
        try:
            return load_t2_levels_and_geoms(version)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

    def _historical(self, o, daily_ds, observed: date, nodata):
        path: Path | None = o["historical_raster"]
        if path is None:
            return np.zeros((daily_ds.width * daily_ds.height, 0)), []
        if not path.exists():
            raise CommandError(f"No existe --historical-raster: {path}")
        window = o["window_days"]

        def usable(d: date) -> bool:
            return d.year != observed.year and d < observed and within_climatology_window(observed, d, window)

        if path.is_dir():
            picked = []
            for f in sorted(x for x in path.iterdir() if x.suffix.lower() in RASTER_SUFFIXES):
                m = DATE_IN_NAME.search(f.name)
                if not m:
                    raise CommandError(f"Sin YYYY-MM-DD en el nombre histórico {f.name!r}.")
                d = _parse_date(m.group(1), f.name)
                if usable(d):
                    picked.append((d, f))
            cols, dates = [], []
            for d, f in picked:
                with _open(f, o["historical_variable"]) as ds:
                    _check_grid(ds, f.name)
                    _same_grid(daily_ds, ds, f.name)
                    nd = o["nodata"] if o["nodata"] is not None else ds.nodata
                    cols.append(_read(ds, [1], nd, f.name))
                dates.append(d)
            return (np.concatenate(cols, axis=1) if cols else np.zeros((daily_ds.width * daily_ds.height, 0))), dates
        with _open(path, o["historical_variable"]) as ds:
            _check_grid(ds, "histórico")
            _same_grid(daily_ds, ds, "histórico")
            if o["historical_dates_file"]:
                try:
                    raw = json.loads(o["historical_dates_file"].read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise CommandError(f"No se pudo leer --historical-dates-file: {exc}") from exc
                dates = [_parse_date(str(x), "fecha histórica") for x in (raw["dates"] if isinstance(raw, dict) else raw)]
            elif o["historical_start_date"]:
                start = _parse_date(o["historical_start_date"], "historical-start-date")
                dates = [date.fromordinal(start.toordinal() + k) for k in range(ds.count)]
            else:
                raise CommandError("El histórico multibanda requiere --historical-start-date o --historical-dates-file.")
            if len(dates) != ds.count:
                raise CommandError(f"El histórico tiene {ds.count} bandas y {len(dates)} fechas.")
            if any(a >= b for a, b in zip(dates, dates[1:])):
                raise CommandError("Las fechas históricas deben ser estrictamente crecientes.")
            idx = [k + 1 for k, d in enumerate(dates) if usable(d)]
            nd = o["nodata"] if o["nodata"] is not None else ds.nodata
            return _read(ds, idx, nd, "histórico") if idx else np.zeros((ds.width * ds.height, 0)), [dates[k - 1] for k in idx]

    # --- ejecución ----------------------------------------------------------------------------------------
    def handle(self, *args, **o):
        observed = _parse_date(o["observed_date"], "observed-date")
        if not 0 <= o["window_days"] <= 182:
            raise CommandError("--window-days debe estar entre 0 y 182.")
        if not 0 <= o["min_valid_area_pct"] <= 100 or o["low_baseline_mm"] < 0:
            raise CommandError("--min-valid-area-pct debe estar en [0,100] y --low-baseline-mm >= 0.")
        product = o["product"].strip()
        baseline_product = (o["baseline_product"] or product).strip()
        try:
            src = validate_product(product, "--product")
            validate_product(baseline_product, "--baseline-product")
            mixed = is_mixed_product(product, baseline_product)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        version = o["version"].strip()
        if not T2Version.objects.filter(pk=version).exists():
            raise CommandError(f"No existe la versión T2 {version!r}.")
        asset = None
        if o["source_asset_id"] is not None:
            asset = SourceAsset.objects.filter(pk=o["source_asset_id"]).first()
            if asset is None:
                raise CommandError(f"No existe SourceAsset id={o['source_asset_id']}.")
            if validate_product(asset.product, "SourceAsset.product").family != src.family:
                raise CommandError("SourceAsset.product y --product son de familias distintas.")
        else:
            self.stderr.write(self.style.WARNING("Sin --source-asset-id: las filas quedan sin fuente auditable."))
        if not o["daily_raster"].is_file():
            raise CommandError(f"No existe --daily-raster: {o['daily_raster']}")

        levels, geoms_by_level = self._levels_and_geoms(version)
        if o["daily_raster"].suffix.lower() == ".npz":
            with np.load(o["daily_raster"], allow_pickle=False) as z:
                data = z["data"]
                stack_dates = [_parse_date(str(x), "fecha en pila .npz") for x in z["dates"]]
                transform = Affine(*[float(x) for x in z["transform"]])
            _, height, width = data.shape
            obs_iso = observed.isoformat()
            obs_matches = [i for i, d in enumerate(stack_dates) if d == observed]
            if not obs_matches:
                raise CommandError(f"La pila .npz no contiene la fecha observada {obs_iso}.")
            daily = data[obs_matches[0]].reshape(-1).astype("float64")
            if o["historical_raster"] is None:
                window = o["window_days"]
                hist_idx = [
                    i for i, d in enumerate(stack_dates)
                    if d.year != observed.year and d < observed and within_climatology_window(observed, d, window)
                ]
                if hist_idx:
                    bands = data[hist_idx].reshape(len(hist_idx), -1).T.astype("float64")
                    band_dates = [stack_dates[i] for i in hist_idx]
                else:
                    bands, band_dates = np.zeros((width * height, 0), dtype="float64"), []
            else:
                class _StackGrid:
                    pass
                sg = _StackGrid()
                sg.width, sg.height, sg.transform = width, height, transform
                bands, band_dates = self._historical(o, sg, observed, o["nodata"])
        else:
            with _open(o["daily_raster"], o["daily_variable"]) as ds:
                _check_grid(ds, "daily-raster")
                if not 1 <= o["daily_band"] <= ds.count:
                    raise CommandError("--daily-band fuera de rango.")
                nodata = o["nodata"] if o["nodata"] is not None else ds.nodata
                daily = _read(ds, [o["daily_band"]], nodata, "daily-raster")[:, 0]
                bands, band_dates = self._historical(o, ds, observed, nodata)
                height, width, transform = ds.height, ds.width, ds.transform

        overlaps_by_level = {
            lvl: build_overlaps(geoms_by_level[lvl], transform, height, width)
            for lvl in LEVEL_ORDER
        }
        baselines_by_level: dict[str, np.ndarray] = {}
        for lvl in LEVEL_ORDER:
            lvl_sampling = o["n2_sampling"] if lvl == "n2" else "areal"
            base_lvl, _ = climatology_baseline(
                overlaps_by_level[lvl],
                bands,
                min_valid_area_pct=o["min_valid_area_pct"],
                statistic=o["baseline_statistic"],
                sampling=lvl_sampling,
            )
            baselines_by_level[lvl] = base_lvl
        baseline = baselines_by_level["n2"]
        result = compute_direct_levels(
            levels,
            overlaps_by_level,
            daily,
            baselines_by_level,
            min_valid_area_pct=o["min_valid_area_pct"],
            low_baseline_threshold_mm=o["low_baseline_mm"],
            mixed_product=mixed,
            n2_sampling=o["n2_sampling"],
        )
        problems = verify_rows(result)
        if problems:
            raise CommandError("Inconsistencia zonal en memoria:\n" + "\n".join(problems[:10]))

        as_of = datetime.now(timezone.utc)
        if o["data_as_of"]:
            try:
                as_of = datetime.fromisoformat(o["data_as_of"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise CommandError("--data-as-of debe ser ISO-8601.") from exc
            if as_of.tzinfo is None:
                as_of = as_of.replace(tzinfo=timezone.utc)
        total = sum(len(r) for r in result.values())
        published = sum(r["value_mm"] is not None for rows in result.values() for r in rows)
        summary = (f"{total} filas ({published} con valor) para {observed}, {len(band_dates)} días históricos "
                   f"({min(band_dates) if band_dates else '-'}..{max(band_dates) if band_dates else '-'}), "
                   f"N2 con baseline: {int(np.isfinite(baseline).sum())}/{len(baseline)}")
        if o["dry_run"]:
            self.stdout.write(self.style.WARNING(f"Simulación: {summary}; no se escribió en la base."))
            return

        objs = []
        for rows in result.values():
            for r in rows:
                objs.append(TerritorialRainfallDaily(
                    observed_date=observed, index_code="rainfall", product=product,
                    product_version=o["product_version"].strip(), aggregation_scope=o["aggregation_scope"],
                    source_asset=asset, data_as_of=as_of, formula_version=o["formula_version"].strip(),
                    geometry_version=version,
                    baseline_start=min(band_dates) if band_dates else None,
                    baseline_end=max(band_dates) if band_dates else None,
                    baseline_window_days=o["window_days"] if band_dates else None,
                    baseline_statistic=o["baseline_statistic"] if band_dates else "",
                    low_baseline_threshold_mm=o["low_baseline_mm"], baseline_product=baseline_product,
                    mixed_product=mixed, **{k: v for k, v in r.items() if k in {
                        "level", "node_id", "parent_node_id", "value_mm", "baseline", "anomaly", "anomaly_pct",
                        "ratio", "percentile", "classification", "valid_area_pct", "n_cells", "quality",
                        "missing_reason", "area_km2"}}))
        with transaction.atomic():
            TerritorialRainfallDaily.objects.bulk_create(
                objs, batch_size=2000, update_conflicts=True, unique_fields=UNIQUE_FIELDS, update_fields=MODEL_FIELDS)

        stored = verify_stored(version, observed, product, o["product_version"].strip(), o["aggregation_scope"])
        if stored:
            raise CommandError("padre != agregación de hijos en la base:\n" + "\n".join(stored[:10]))
        self.stdout.write(self.style.SUCCESS(f"Lluvia T2 FORMA cargada: {summary}. Verificación padre = hijos: OK."))
