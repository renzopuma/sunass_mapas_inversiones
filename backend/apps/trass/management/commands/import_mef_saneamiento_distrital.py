from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.trass.mef_gasto_loader import (
    discover_mef_gasto_files,
    import_mef_saneamiento_files,
)


class Command(BaseCommand):
    help = "Importa en streaming los CSV MEF Gasto Saneamiento (Función 18) desde HuarzuDocs/dataset."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir",
            default=str(settings.MEF_GASTO_DATASET_DIR),
            help="Directorio con CSVs MEF (default: HuarzuDocs/dataset).",
        )
        parser.add_argument(
            "--year",
            type=int,
            action="append",
            dest="years",
            help="Año(s) específico(s) a procesar.",
        )
        parser.add_argument(
            "--file",
            default=None,
            help="Ruta a un único CSV MEF específico.",
        )

    def handle(self, *args, **options):
        dataset_dir = Path(options["dir"])
        if options["file"]:
            files = [Path(options["file"])]
        else:
            files = discover_mef_gasto_files(dataset_dir, years=options["years"])

        if not files:
            self.stdout.write(
                self.style.WARNING(f"No se encontraron archivos CSV MEF en {dataset_dir}.")
            )
        run = import_mef_saneamiento_files(files, dataset_dir)
        self.stdout.write(
            self.style.SUCCESS(
                f"import_mef_saneamiento_distrital {run.status}: "
                f"saneamiento={run.rows_fetched} mensual_rows={run.rows_upserted} summary={run.summary}"
            )
        )
