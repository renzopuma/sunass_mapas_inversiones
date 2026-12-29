from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from celery import shared_task
from django.core.management import call_command

from water_monitor.celery import redis_task_lock

LIMA_TZ = ZoneInfo("America/Lima")
RAIN_USER_AGENT = "sunass-t2-rainfall-offline/1.0"
CHIRPS_PRELIM_URL = (
    "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily/prelim/sat/"
    "{yyyy}/chirps-v3.0.prelim.{yyyy}.{mm}.{dd}.tif"
)
CPC_TIME_URL = "https://psl.noaa.gov/thredds/dodsC/Datasets/cpc_global_precip/precip.{year}.nc.ascii?time"


def _latest_chirps_date(today: date, max_lag_days: int = 5) -> date:
    """Devuelve la fecha preliminar CHIRPS más reciente disponible en UCSB."""
    headers = {"User-Agent": RAIN_USER_AGENT}
    for lag in range(2, max_lag_days + 1):
        candidate = today - timedelta(days=lag)
        url = CHIRPS_PRELIM_URL.format(
            yyyy=f"{candidate.year:04d}",
            mm=f"{candidate.month:02d}",
            dd=f"{candidate.day:02d}",
        )
        for attempt in range(2):
            try:
                resp = requests.head(url, headers=headers, timeout=20, allow_redirects=True)
            except requests.RequestException:
                break
            if resp.status_code == 200:
                return candidate
            if resp.status_code == 429 and attempt == 0:
                time.sleep(3.0)
                continue
            break
        if lag < max_lag_days:
            time.sleep(1.0)
    return today - timedelta(days=2)


def _latest_cpc_date(today: date) -> date:
    """Consulta la última fecha publicada en NOAA PSL/CPC para el año actual."""
    url = CPC_TIME_URL.format(year=today.year)
    resp = requests.get(url, headers={"User-Agent": RAIN_USER_AGENT}, timeout=30)
    resp.raise_for_status()
    m = re.search(r"time\s*(?:\[|\=)\s*(\d+)", resp.text)
    if not m:
        raise RuntimeError(f"No se pudo interpretar longitud temporal CPC en {url}")
    n_days = int(m.group(1))
    return date(today.year, 1, 1) + timedelta(days=n_days - 1)


@shared_task(
    bind=True,
    autoretry_for=(OSError, RuntimeError),
    retry_backoff=True,
    max_retries=3,
)
def sync_rainfall_forecast_task(self):
    """Sincroniza pronóstico ECMWF (+1/+3/+7/+15d) para todos los niveles T2 (incl. N2)."""
    with redis_task_lock("sync_rainfall_forecast", timeout=1800) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}
        call_command("sync_t2_rainfall_forecast")
        return {"status": "success"}


@shared_task(
    bind=True,
    autoretry_for=(OSError, RuntimeError),
    retry_backoff=True,
    max_retries=3,
)
def sync_cpc_monitor_rainfall_task(self, target_date: str | None = None):
    """Descarga NOAA CPC 0.5° y calcula ventanas multi-día (1/7/15/30d) en PostGIS."""
    from apps.catalog.t2 import active_geometry_version

    with redis_task_lock("sync_cpc_monitor", timeout=3300) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}

        today = datetime.now(LIMA_TZ).date()
        obs_date = date.fromisoformat(target_date) if target_date else _latest_cpc_date(today)
        version = active_geometry_version("t2-n1")
        stack_path = Path(f"/tmp/cpc_{obs_date.isoformat()}.npz")
        try:
            call_command(
                "fetch_cpc_rainfall",
                observed_date=obs_date.isoformat(),
                last_year=obs_date.year - 1,
                out=stack_path,
            )
            call_command(
                "monitor_t2_rainfall",
                version=version,
                stack=stack_path,
                product_version="v1.0-rt",
            )
        finally:
            stack_path.unlink(missing_ok=True)
        return {
            "status": "success",
            "observed_date": obs_date.isoformat(),
            "version": version,
        }


@shared_task(
    bind=True,
    autoretry_for=(OSError, RuntimeError),
    retry_backoff=True,
    max_retries=3,
)
def sync_chirps_observed_rainfall_task(
    self,
    target_date: str | None = None,
    n2_sampling: str = "areal",
):
    """Descarga CHIRPS 0.05° y asigna lluvia observada a T2 FORMA (N2 sin promedios)."""
    from apps.catalog.t2 import active_geometry_version

    with redis_task_lock("sync_chirps_observed", timeout=3300) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}

        today = datetime.now(LIMA_TZ).date()
        obs_date = date.fromisoformat(target_date) if target_date else _latest_chirps_date(today)

        version = active_geometry_version("t2-n1")
        stack_path = Path(f"/tmp/chirps_{obs_date.isoformat()}.npz")
        try:
            call_command(
                "fetch_chirps_rainfall",
                observed_date=obs_date.isoformat(),
                first_year=2022,
                last_year=obs_date.year - 1,
                before=2,
                after=2,
                workers=1,
                out=stack_path,
            )
            call_command(
                "assign_t2_rainfall",
                version=version,
                daily_raster=stack_path,
                observed_date=obs_date.isoformat(),
                product="CHIRPS-v3.0-daily-sat",
                product_version="v3.0-prelim",
                n2_sampling=n2_sampling,
            )
        finally:
            stack_path.unlink(missing_ok=True)
        return {
            "status": "success",
            "observed_date": obs_date.isoformat(),
            "version": version,
            "n2_sampling": n2_sampling,
        }


@shared_task(
    bind=True,
    autoretry_for=(OSError, RuntimeError),
    retry_backoff=True,
    max_retries=3,
)
def sync_interrupciones_task(self, incremental: bool = True):
    """Importa interrupciones SUNASS, concilia sectores con T2 y sanea impacto."""
    with redis_task_lock("sync_interrupciones", timeout=1800) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}
        call_command("import_t2_interrupciones", incremental=incremental)
        call_command("conciliar_interrupciones_t2")
        call_command("sanear_impacto_interrupciones")
        return {"status": "success", "incremental": incremental}


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    max_retries=2,
)
def enrich_t2_names_task(self):
    """Mantiene actualizados los nombres representativos en N1, N1.5 y N2."""
    with redis_task_lock("enrich_t2_names", timeout=600) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}
        call_command("enrich_t2_names")
        return {"status": "success"}
