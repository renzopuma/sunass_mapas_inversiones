from __future__ import annotations

from celery import shared_task
from django.conf import settings
from django.core.management import call_command

from apps.catalog.models import SourceAsset
from apps.ingestion.mef import fetch_snapshot, make_scope_key, persist_snapshot
from apps.ingestion.storage import store_mef_snapshot
from water_monitor.celery import redis_task_lock


@shared_task(bind=True, autoretry_for=(OSError, RuntimeError), retry_backoff=True, max_retries=3)
def sync_mef_task(self, filters: dict[str, str] | None = None, limit: int = 1000):
    """Tarea programable; los lotes se ejecutan fuera del proceso web."""
    import requests

    with redis_task_lock("sync_mef", timeout=3300) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}

        filters = dict(filters or {})
        with requests.Session() as session:
            session.headers.update({"User-Agent": "water-monitor-pe/0.1", "Accept": "application/json"})
            fetched = fetch_snapshot(
                session,
                resource_id=settings.MEF_RESOURCE_ID,
                filters=filters,
                limit=limit,
            )
        scope_key = make_scope_key(settings.MEF_RESOURCE_ID, filters)
        raw_uri = store_mef_snapshot(fetched.records, scope_key)
        run = persist_snapshot(
            fetched,
            resource_id=settings.MEF_RESOURCE_ID,
            filters=filters,
            scope_key=scope_key,
        )
        SourceAsset.objects.create(
            source="MEF",
            product="Detalle de inversiones",
            version=settings.MEF_RESOURCE_ID,
            storage_uri=raw_uri,
            status="RAW",
            process_version="water-monitor-pe/0.1",
            metadata={"run_id": run.pk, "filters": filters, "api_total": fetched.api_total},
        )
        return {"run_id": run.pk, "inserted": run.inserted, "updated": run.updated}


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def sync_geoinvierte_nacional_task(self, departamento: str = "", funcion: str = "SANEAMIENTO"):
    """Sincronización nacional periódica de inversiones con ArcGIS GeoInvierte del MEF."""
    with redis_task_lock("sync_geoinvierte_nacional", timeout=3300) as acquired:
        if not acquired:
            return {"status": "skipped_locked"}

        call_command("sync_geoinvierte_nacional", departamento=departamento, funcion=funcion)
        return {"status": "success", "departamento": departamento or "ALL", "funcion": funcion}
