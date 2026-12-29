"""Sincroniza pronóstico de precipitación (+1d, +3d, +7d, +15d) sobre los nodos T2 FORMA."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.catalog.t2 import active_geometry_version
from apps.catalog.models import SourceAsset, T2Version, TerritorialRainfallDaily, TerritorialRainfallForecast
from apps.catalog.rainfall_forecast import (
    DEFAULT_MIN_VALID_AREA_PCT,
    HORIZONS_DAYS,
    INDEX_BY_HORIZON,
    compute_forecast_hierarchy,
    fetch_forecast_run,
)
from apps.catalog.rainfall_zonal import LEVEL_ORDER, build_overlaps, load_t2_levels_and_geoms, verify_rows

UNIQUE_FIELDS = [
    "level",
    "node_id",
    "issue_date",
    "issue_cycle",
    "horizon_days",
    "model_name",
    "geometry_version",
]

UPDATE_FIELDS = [
    "parent_node_id",
    "target_date",
    "index_code",
    "model_version",
    "source_asset",
    "value_mm",
    "baseline",
    "anomaly",
    "anomaly_pct",
    "ratio",
    "classification",
    "baseline_product",
    "mixed_product",
    "valid_area_pct",
    "n_cells",
    "area_km2",
    "data_as_of",
]

ROW_KEYS = {
    "level",
    "node_id",
    "parent_node_id",
    "index_code",
    "value_mm",
    "baseline",
    "anomaly",
    "anomaly_pct",
    "ratio",
    "classification",
    "mixed_product",
    "valid_area_pct",
    "n_cells",
    "area_km2",
}


def _latest_cpc_level_baseline(version: str, level_code: str, node_ids: list[str]) -> tuple[np.ndarray, str, object]:
    """Obtiene la baseline diaria observada más reciente de CPC para un nivel T2 dado."""

    qs = TerritorialRainfallDaily.objects.filter(
        geometry_version=version,
        level=level_code,
        index_code="rainfall",
    )
    cpc_qs = qs.filter(product__startswith="CPC")
    ref = cpc_qs.order_by("-observed_date").values("observed_date", "product").first()
    if ref is None:
        ref = qs.order_by("-observed_date").values("observed_date", "product").first()
    if ref is None:
        return np.full(len(node_ids), np.nan, dtype=np.float64), "", None

    obs_date = ref["observed_date"]
    product = ref["product"]
    base_map = dict(
        qs.filter(observed_date=obs_date, product=product).values_list("node_id", "baseline")
    )
    arr = np.array(
        [float(v) if v is not None else np.nan for v in (base_map.get(nid) for nid in node_ids)],
        dtype=np.float64,
    )
    return arr, product, obs_date


def _latest_cpc_n2_baseline(version: str, n2_ids: list[str]) -> tuple[np.ndarray, str, object]:
    """Obtiene la baseline diaria observada más reciente de CPC por nodo N2."""

    return _latest_cpc_level_baseline(version, "t2-n2", n2_ids)


def _latest_cpc_baselines_by_level(
    version: str,
    levels: dict[str, tuple[list[str], list[str | None]]],
) -> tuple[dict[str, np.ndarray], str, object]:
    """Obtiene la baseline diaria observada más reciente de CPC para cada nivel T2."""

    baselines: dict[str, np.ndarray] = {}
    ref_product = ""
    ref_obs_date = None
    for lvl in LEVEL_ORDER:
        if lvl not in levels:
            continue
        arr, prod, obs_dt = _latest_cpc_level_baseline(version, f"t2-{lvl}", levels[lvl][0])
        baselines[lvl] = arr
        if not ref_product and prod:
            ref_product = prod
        if ref_obs_date is None and obs_dt is not None:
            ref_obs_date = obs_dt
    return baselines, ref_product, ref_obs_date


def verify_forecast_stored(
    version: str,
    issue_date,
    issue_cycle: str,
    horizon_days: int,
    model_name: str,
) -> list[str]:
    """Relee las filas guardadas de ``TerritorialRainfallForecast`` y valida padre = hijos."""

    rows = TerritorialRainfallForecast.objects.filter(
        geometry_version=version,
        issue_date=issue_date,
        issue_cycle=issue_cycle,
        horizon_days=horizon_days,
        model_name=model_name,
    ).values("level", "node_id", "parent_node_id", "value_mm", "baseline", "valid_area_pct", "area_km2")
    by_level: dict[str, list[dict]] = {lvl: [] for lvl in LEVEL_ORDER}
    for r in rows:
        lvl = r["level"].removeprefix("t2-")
        if lvl in by_level:
            by_level[lvl].append(r)
    return verify_rows(by_level)


class Command(BaseCommand):
    help = "Descarga pronóstico de lluvia (ECMWF/GFS) y carga agregados T2 FORMA en TerritorialRainfallForecast."

    def create_parser(self, prog_name, subcommand, **kwargs):
        kwargs.setdefault("conflict_handler", "resolve")
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser):
        parser.add_argument(
            "--version",
            default="",
            help="Versión T2 FORMA (t2_version.id). Por defecto usa la versión T2 activa.",
        )
        parser.add_argument(
            "--source",
            choices=("auto", "ecmwf", "gfs"),
            default="auto",
            help="Fuente de pronóstico (auto intenta ECMWF y hace fallback a GFS).",
        )
        parser.add_argument(
            "--horizons",
            default=",".join(str(h) for h in HORIZONS_DAYS),
            help="Horizontes en días separados por coma (ej. 1,3,7,15).",
        )
        parser.add_argument(
            "--min-valid-area-pct",
            type=float,
            default=DEFAULT_MIN_VALID_AREA_PCT,
        )
        parser.add_argument("--dry-run", action="store_true")

    def _register_asset(self, run, horizons: tuple[int, ...]) -> SourceAsset:
        sample_urls = [run.grids[h].source_url for h in horizons]
        storage_uri = sample_urls[0]
        total_bytes = sum(run.grids[h].n_bytes for h in horizons)
        asset, _ = SourceAsset.objects.update_or_create(
            source=run.model_name,
            product=f"{run.model_name}-TP",
            version=f"{run.issue_date.isoformat()}-{run.issue_cycle}",
            storage_uri=storage_uri,
            defaults={
                "acquisition_date": run.issue_date,
                "crs": "EPSG:4326",
                "resolution": "0.25 deg",
                "license": run.license_text,
                "status": "PROCESSED",
                "process_version": "sync_t2_rainfall_forecast/v1",
                "metadata": {
                    "issue_date": run.issue_date.isoformat(),
                    "issue_cycle": run.issue_cycle,
                    "horizons_days": list(horizons),
                    "total_bytes_downloaded": total_bytes,
                    "urls": sample_urls,
                },
            },
        )
        return asset

    def handle(self, *args, **options):
        version = (options["version"] or "").strip() or (active_geometry_version("t2-n1") or "")
        if not version:
            raise CommandError("No se encontró versión T2 activa; especifique --version.")
        if not T2Version.objects.filter(pk=version).exists():
            raise CommandError(f"No existe la versión T2 {version!r}.")

        try:
            horizons = tuple(int(h.strip()) for h in options["horizons"].split(",") if h.strip())
        except ValueError as exc:
            raise CommandError(f"--horizons inválido: {options['horizons']!r}") from exc
        if not horizons or not set(horizons) <= set(HORIZONS_DAYS):
            raise CommandError(f"--horizons debe ser subconjunto de {HORIZONS_DAYS}.")

        try:
            levels, geoms_by_level = load_t2_levels_and_geoms(version)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        n2_ids = levels["n2"][0]
        baselines_by_level, baseline_product, baseline_obs_date = _latest_cpc_baselines_by_level(version, levels)
        n2_base_1d = baselines_by_level["n2"]
        n_base_valid = int(np.isfinite(n2_base_1d).sum())
        self.stdout.write(
            f"Versión T2: {version} | N2={len(n2_ids)} | Niveles={len(levels)} | Baseline CPC ({baseline_obs_date}, {baseline_product}): "
            f"{n_base_valid}/{len(n2_ids)} nodos N2"
        )

        run = fetch_forecast_run(source=options["source"], horizons=horizons)
        self.stdout.write(
            f"Corrida descargada: {run.model_name} ({run.model_version}) "
            f"{run.issue_date.isoformat()} {run.issue_cycle}"
        )

        ov_cache: dict[tuple, dict[str, object]] = {}
        results_by_horizon: dict[int, dict[str, list[dict]]] = {}
        for days in horizons:
            grid = run.grids[days]
            grid_key = (grid.height, grid.width, tuple(grid.transform)[:6])
            if grid_key not in ov_cache:
                ov_cache[grid_key] = {
                    lvl: build_overlaps(geoms_by_level[lvl], grid.transform, grid.height, grid.width)
                    for lvl in LEVEL_ORDER
                    if lvl in geoms_by_level
                }
            overlaps_by_level = ov_cache[grid_key]
            res = compute_forecast_hierarchy(
                levels,
                overlaps_by_level,
                grid.array_mm,
                baselines_by_level,
                days,
                min_valid_area_pct=options["min_valid_area_pct"],
            )
            results_by_horizon[days] = res
            pub = sum(1 for rows in res.values() for r in rows if r["value_mm"] is not None)
            total = sum(len(rows) for rows in res.values())
            self.stdout.write(
                f"  +{days:>2}d ({INDEX_BY_HORIZON[days]}): {grid.n_bytes / 1024:.1f} KB en {grid.elapsed_s:.2f}s | "
                f"{pub}/{total} nodos con valor | verify_rows=OK"
            )

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Simulación (--dry-run): no se escribió en la base."))
            return

        asset = self._register_asset(run, horizons)
        as_of = datetime.now(timezone.utc)
        objs: list[TerritorialRainfallForecast] = []
        for days, res in results_by_horizon.items():
            target_dt = run.issue_date + timedelta(days=days)
            for rows in res.values():
                for r in rows:
                    objs.append(
                        TerritorialRainfallForecast(
                            issue_date=run.issue_date,
                            issue_cycle=run.issue_cycle,
                            target_date=target_dt,
                            horizon_days=days,
                            model_name=run.model_name,
                            model_version=run.model_version,
                            source_asset=asset,
                            geometry_version=version,
                            baseline_product=baseline_product,
                            data_as_of=as_of,
                            **{k: v for k, v in r.items() if k in ROW_KEYS},
                        )
                    )

        with transaction.atomic():
            TerritorialRainfallForecast.objects.bulk_create(
                objs,
                batch_size=2000,
                update_conflicts=True,
                unique_fields=UNIQUE_FIELDS,
                update_fields=UPDATE_FIELDS,
            )

        for days in horizons:
            bad = verify_forecast_stored(version, run.issue_date, run.issue_cycle, days, run.model_name)
            if bad:
                raise CommandError(f"+{days}d: padre != agregación de hijos en BD:\n" + "\n".join(bad[:10]))

        self.stdout.write(
            self.style.SUCCESS(
                f"Pronóstico cargado: {len(objs)} filas para {run.issue_date} {run.issue_cycle} "
                f"({run.model_name}, SourceAsset {asset.pk}). Verificación padre = hijos en BD: OK."
            )
        )
