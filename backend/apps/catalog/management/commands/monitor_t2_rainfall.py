"""Monitor de lluvia actual vs histórico sobre los nodos FORMA (macro, región, N1, N1.5, N2).

Entrada: la pila ``.npz`` de ``fetch_chirps_rainfall`` (un solo producto para el año observado y su histórico, así que la
comparación es de mismo producto). Para cada ventana de 1, 7, 15 y 30 días calcula por N2 (geometría original, media areal
ponderada por área de intersección con las celdas) el valor, la baseline climatológica de ±7 días, anomalía, razón, percentil,
SPI empírico y clase, y sube a N1.5/N1/región/macro (ver ``apps.catalog.rainfall_monitor``). Escribe
``TerritorialRainfallDaily`` con ``index_code`` = ``rainfall`` (1 día), ``rainfall_acc07d``, ``rainfall_acc15d``,
``rainfall_acc30d`` (upsert idempotente) y relee de la base para comprobar padre = media ponderada de hijos.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rasterio.transform import Affine

from apps.catalog.models import SourceAsset, T2Version, TerritorialRainfallDaily
from apps.catalog.rainfall_monitor import (
    HALF_WINDOW_DAYS,
    INDEX_CODE,
    LOW_BASELINE_MM_DAY,
    WINDOWS,
    monitor_hierarchy,
    window_samples,
)
from apps.catalog.rainfall_zonal import (
    LEVEL_ORDER,
    RAINFALL_DAILY_UNIQUE_FIELDS as UNIQUE_FIELDS,
    build_overlaps,
    load_t2_levels_and_geoms,
    verify_rows,
    verify_stored_rainfall as verify_stored,
)

FIELDS = ["parent_node_id", "source_asset", "value_mm", "baseline", "anomaly", "anomaly_pct", "ratio", "percentile",
          "zscore", "classification", "valid_area_pct", "n_cells", "quality", "missing_reason", "data_as_of",
          "formula_version", "baseline_start", "baseline_end", "baseline_window_days", "baseline_statistic",
          "low_baseline_threshold_mm", "baseline_product", "mixed_product", "area_km2"]
ROW_KEYS = {"level", "node_id", "parent_node_id", "value_mm", "baseline", "anomaly", "anomaly_pct", "ratio", "percentile",
            "zscore", "classification", "valid_area_pct", "n_cells", "quality", "missing_reason", "area_km2"}
CPC_LICENSE = ("Datos de libre disponibilidad de NOAA PSL/CPC sin licencia explícita; PSL pide reconocer 'datos proporcionados por NOAA PSL, "
               "Boulder, Colorado, EE. UU.' (https://psl.noaa.gov). Citar Xie et al. 2007 y Chen et al. 2008 (análisis CPC de pluviómetros)")
CHIRPS_LICENSE = ("CC BY 4.0 (el UCSB CHC lo declara también de dominio público); citar CHIRPS3 Data Repository, "
                  "doi:10.15780/G2JQ0P (2025), y Funk et al. 2026, Sci. Data 13:718, doi:10.1038/s41597-026-07096-4")


def load_stack(path: Path) -> dict:
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


class Command(BaseCommand):
    help = "Calcula lluvia 1/7/15/30 días vs climatología de mismo producto en los nodos FORMA y la carga a la base."

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, p):
        p.add_argument("--version", required=True, help="Versión T2 FORMA (t2_version.id).")
        p.add_argument("--stack", type=Path, required=True, help=".npz de fetch_chirps_rainfall.")
        p.add_argument("--product-version", default="v1.0-rt")
        p.add_argument("--formula-version", default="t2-rain-monitor/v1")
        p.add_argument("--aggregation-scope", default="T2_FORMA_AREA_WEIGHTED")
        p.add_argument("--windows", default=",".join(str(w) for w in WINDOWS))
        p.add_argument("--min-valid-area-pct", type=float, default=50.0)
        p.add_argument("--source-asset-id", type=int, help="Si falta, se registra un SourceAsset con la proveniencia de la pila.")
        p.add_argument("--data-as-of")
        p.add_argument("--dry-run", action="store_true")

    def _asset(self, stack: dict, path: Path, o) -> SourceAsset:
        if o["source_asset_id"] is not None:
            asset = SourceAsset.objects.filter(pk=o["source_asset_id"]).first()
            if asset is None:
                raise CommandError(f"No existe SourceAsset id={o['source_asset_id']}.")
            return asset
        kinds = stack["kind"]
        dates = [str(d) for d in stack["dates"]]
        product = str(stack["product"])
        t = [float(x) for x in stack["transform"]]
        is_cpc = product.startswith("CPC")
        meta = {
            "n_files_o_dias": len(dates), "first_date": min(dates), "last_date": max(dates),
            "kinds": {str(k): int((kinds == k).sum()) for k in np.unique(kinds)},
            "urls_sample": [str(u) for u in np.unique(stack["urls"])[:3]],
            "sha256_data_array": str(stack["sha256_data"]), "grid_step_deg": t[0],
            "nota": ("Análisis de pluviómetros interpolado (GTS); celdas sin pluviómetro quedan NaN. RT = tiempo casi real, "
                     "puede revisarse luego." if is_cpc else
                     "CHIRPS3: total pentadal CHIRPS con distribución diaria IMERG Late V07 ('sat'); prelim = sin control de calidad final."),
        }
        defaults = {
            "acquisition_date": date.fromisoformat(str(stack["observed"])), "crs": "EPSG:4326",
            "resolution": f"{t[0]} deg", "checksum": f"sha256:{stack['sha256_data']}",
            "license": CPC_LICENSE if is_cpc else CHIRPS_LICENSE, "status": "PROCESSED",
            "process_version": "fetch_cpc_rainfall/v1" if is_cpc else "fetch_chirps_rainfall/v1", "metadata": meta}
        asset, _ = SourceAsset.objects.update_or_create(
            source="NOAA_PSL_CPC_GLOBAL_PRECIP" if is_cpc else "CHIRPS_V3_UCSB_CHC", product=product,
            version=o["product_version"], storage_uri=path.resolve().as_uri(), defaults=defaults)
        return asset

    def handle(self, *a, **o):
        stack = load_stack(o["stack"])
        observed = date.fromisoformat(str(stack["observed"]))
        product = str(stack["product"])
        windows = [int(w) for w in o["windows"].split(",") if w.strip()]
        if not set(windows) <= set(WINDOWS):
            raise CommandError(f"--windows debe ser subconjunto de {WINDOWS}.")
        version = o["version"].strip()
        if not T2Version.objects.filter(pk=version).exists():
            raise CommandError(f"No existe la versión T2 {version!r}.")
        dates = [date.fromisoformat(str(d)) for d in stack["dates"]]
        data = stack["data"]
        t = Affine(*[float(x) for x in stack["transform"]])
        try:
            levels, geoms_by_level = load_t2_levels_and_geoms(version)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        overlaps_by_level = {
            lvl: build_overlaps(geoms_by_level[lvl], t, data.shape[1], data.shape[2])
            for lvl in LEVEL_ORDER
        }
        self.stdout.write(
            f"Pila {data.shape}, {len(geoms_by_level['n2'])} N2 ({len(overlaps_by_level['n2'].node)} pares), "
            f"{len(LEVEL_ORDER)} niveles directos (incl. t2-nacional)."
        )
        asset = None if o["dry_run"] else self._asset(stack, o["stack"], o)
        as_of = datetime.now(timezone.utc)
        if o["data_as_of"]:
            as_of = datetime.fromisoformat(o["data_as_of"].replace("Z", "+00:00"))
        per_window: dict[int, dict[str, list[dict]]] = {}
        meta_window: dict[int, tuple[date, date]] = {}
        for k in windows:
            obs, samples, ends = window_samples(data, dates, observed, k)
            if not ends:
                raise CommandError(f"Sin muestras climatológicas para k={k}.")
            n_years = len({e.year for e in ends})
            expected = n_years * (2 * HALF_WINDOW_DAYS + 1)
            result = monitor_hierarchy(levels, overlaps_by_level, obs, samples, k, expected_samples=expected,
                                       min_valid_area_pct=o["min_valid_area_pct"])
            problems = verify_rows(result)
            if problems:
                raise CommandError(f"k={k}: inconsistencia zonal:\n" + "\n".join(problems[:10]))
            per_window[k] = result
            meta_window[k] = (min(ends), max(ends))
            pub = sum(r["value_mm"] is not None for rows in result.values() for r in rows)
            self.stdout.write(f"  k={k:>2}: {sum(len(r) for r in result.values())} filas ({pub} con valor), "
                              f"{len(ends)} muestras ({n_years} años)")
        if o["dry_run"]:
            self.stdout.write(self.style.WARNING("Simulación: no se escribió en la base."))
            return
        objs = []
        for k, result in per_window.items():
            b0, b1 = meta_window[k]
            for rows in result.values():
                for r in rows:
                    objs.append(TerritorialRainfallDaily(
                        observed_date=observed, index_code=INDEX_CODE[k], product=product,
                        product_version=o["product_version"], aggregation_scope=o["aggregation_scope"], source_asset=asset,
                        data_as_of=as_of, formula_version=o["formula_version"], geometry_version=version,
                        baseline_start=b0, baseline_end=b1, baseline_window_days=HALF_WINDOW_DAYS,
                        baseline_statistic="mean", low_baseline_threshold_mm=LOW_BASELINE_MM_DAY * k,
                        baseline_product=product, mixed_product=False,
                        **{key: v for key, v in r.items() if key in ROW_KEYS}))
        with transaction.atomic():
            TerritorialRainfallDaily.objects.bulk_create(
                objs, batch_size=2000, update_conflicts=True, unique_fields=UNIQUE_FIELDS, update_fields=FIELDS)
        for k in per_window:
            bad = verify_stored(version, observed, product, o["product_version"], o["aggregation_scope"], INDEX_CODE[k])
            if bad:
                raise CommandError(f"k={k}: padre != agregación de hijos en la base:\n" + "\n".join(bad[:10]))
        self.stdout.write(self.style.SUCCESS(
            f"Monitor de lluvia cargado: {len(objs)} filas para {observed} (SourceAsset {asset.pk}). Verificación padre = hijos: OK."))
