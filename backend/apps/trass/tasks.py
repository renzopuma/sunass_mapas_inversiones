from __future__ import annotations

from celery import shared_task
from django.conf import settings
from django.core.management import call_command

from water_monitor.celery import redis_task_lock


@shared_task(
    bind=True,
    autoretry_for=(OSError, RuntimeError),
    retry_backoff=True,
    max_retries=2,
)
def sync_trass_suite_task(self, from_year: int | None = None):
    """Sincroniza Oracle TRASS + GSF + SUP_POS y recalcula agregados analíticos."""
    if not settings.ORACLE_ENABLED:
        return {"status": "skipped_disabled"}

    year = int(from_year or settings.ORACLE_WINDOW_START_YEAR)
    with redis_task_lock("sync_trass_suite", timeout=3300) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}
        call_command("sync_trass_oracle", from_year=year)
        call_command("sync_gsf_oracle", from_year=year)
        call_command("precompute_trass_analytics")
        return {"status": "success", "from_year": year}
