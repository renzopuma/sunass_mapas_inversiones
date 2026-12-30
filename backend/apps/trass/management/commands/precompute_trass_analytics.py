from django.core.management.base import BaseCommand

from apps.trass.loaders import precompute_trass_analytics


class Command(BaseCommand):
    help = "Recalcula TrassFocoSemanalDistrito y TrassReincidenciaSuministro."

    def handle(self, *args, **options):
        run = precompute_trass_analytics()
        self.stdout.write(
            self.style.SUCCESS(
                f"precompute_trass_analytics {run.status}: upserted={run.rows_upserted} summary={run.summary}"
            )
        )
