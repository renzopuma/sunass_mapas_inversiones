from __future__ import annotations

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.catalog.models import SourceAsset
from apps.ingestion.mef import build_filters, fetch_snapshot, make_scope_key, persist_snapshot
from apps.ingestion.storage import store_mef_snapshot


class Command(BaseCommand):
    help = "Sincroniza el recurso nacional de inversiones del MEF en PostGIS."

    def add_arguments(self, parser):
        parser.add_argument("--filter", action="append", default=[], metavar="CAMPO=VALOR")
        parser.add_argument("--resource-id", default=settings.MEF_RESOURCE_ID)
        parser.add_argument("--limit", type=int, default=1000)
        parser.add_argument("--timeout", type=int, default=60)
        parser.add_argument("--retries", type=int, default=3)
        parser.add_argument("--allow-empty", action="store_true")
        parser.add_argument("--skip-raw", action="store_true", help="No sube el snapshot al almacenamiento RAW (solo pruebas locales).")

    def handle(self, *args, **options):
        try:
            filters = build_filters(options["filter"])
            if options["limit"] <= 0 or options["timeout"] <= 0 or options["retries"] <= 0:
                raise CommandError("limit, timeout y retries deben ser mayores que cero.")
            with requests.Session() as session:
                session.headers.update({
                    "User-Agent": "water-monitor-pe/0.1",
                    "Accept": "application/json",
                })
                fetched = fetch_snapshot(
                    session,
                    resource_id=options["resource_id"],
                    filters=filters,
                    limit=options["limit"],
                    timeout_seconds=options["timeout"],
                    retries=options["retries"],
                )
            scope_key = make_scope_key(options["resource_id"], filters)
            raw_uri = None if options["skip_raw"] else store_mef_snapshot(fetched.records, scope_key)
            run = persist_snapshot(
                fetched,
                resource_id=options["resource_id"],
                filters=filters,
                scope_key=scope_key,
                allow_empty=options["allow_empty"],
            )
            if raw_uri:
                SourceAsset.objects.create(
                    source="MEF", product="Detalle de inversiones", version=options["resource_id"],
                    storage_uri=raw_uri, status="RAW", process_version="water-monitor-pe/0.1",
                    metadata={"run_id": run.pk, "resource_id": options["resource_id"], "filters": filters,
                              "records_received": fetched.records_received, "records_synced": len(fetched.records),
                              "api_total": fetched.api_total},
                )
        except Exception as exc:
            if isinstance(exc, CommandError):
                raise
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS(f"Sincronización MEF completada (run_id={run.pk})."))
        if raw_uri:
            self.stdout.write(f"Snapshot RAW: {raw_uri}")
        self.stdout.write(
            "Recibidos: {0} | únicos: {1} | sin CUI: {2} | duplicados: {3}".format(
                run.records_received, run.records_synced, run.records_without_cui, run.duplicates_removed
            )
        )
        self.stdout.write(
            "Insertados: {0} | actualizados: {1} | reactivados: {2} | sin cambios: {3} | desactivados: {4}".format(
                run.inserted, run.updated, run.reactivated, run.unchanged, run.deactivated
            )
        )
