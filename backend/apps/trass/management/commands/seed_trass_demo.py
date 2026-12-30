from django.core.management.base import BaseCommand

from apps.trass.loaders import seed_demo_data


class Command(BaseCommand):
    help = "Carga datos demo determinísticos TRASS/GSF/SUP_POS (sin sobreescribir MEF real)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--include-mef",
            action="store_true",
            help="Siembra filas demo MEF solo si MefSaneamientoDistritalAnual está vacía.",
        )
        parser.add_argument("--clear", action="store_true")

    def handle(self, *args, **options):
        run = seed_demo_data(include_mef=options["include_mef"], clear=options["clear"])
        self.stdout.write(
            self.style.SUCCESS(
                f"seed_trass_demo {run.status}: upserted={run.rows_upserted} summary={run.summary}"
            )
        )
