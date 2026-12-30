from django.conf import settings
from django.core.management.base import BaseCommand

from apps.trass.loaders import sync_gsf_from_oracle
from apps.trass.oracle_client import OracleReadOnlyClient


class Command(BaseCommand):
    help = "Sincroniza GSF, Medidas Correctivas, Supervisión Positiva y POI histórico desde Oracle."

    def add_arguments(self, parser):
        parser.add_argument("--from-year", type=int, default=settings.ORACLE_WINDOW_START_YEAR)

    def handle(self, *args, **options):
        with OracleReadOnlyClient() as client:
            run = sync_gsf_from_oracle(client, from_year=options["from_year"])
        self.stdout.write(
            self.style.SUCCESS(
                f"sync_gsf_oracle {run.status}: fetched={run.rows_fetched} upserted={run.rows_upserted}"
            )
        )
