from django.conf import settings
from django.core.management.base import BaseCommand

from apps.trass.loaders import sync_trass_from_oracle
from apps.trass.oracle_client import OracleReadOnlyClient


class Command(BaseCommand):
    help = "Sincroniza catálogos, expedientes y resoluciones desde Oracle TRASS (solo lectura)."

    def add_arguments(self, parser):
        parser.add_argument("--from-year", type=int, default=settings.ORACLE_WINDOW_START_YEAR)
        parser.add_argument("--incremental", action="store_true")

    def handle(self, *args, **options):
        with OracleReadOnlyClient() as client:
            run = sync_trass_from_oracle(client, from_year=options["from_year"])
        self.stdout.write(
            self.style.SUCCESS(
                f"sync_trass_oracle {run.status}: fetched={run.rows_fetched} upserted={run.rows_upserted}"
            )
        )
