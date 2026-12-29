"""Carga el padrón nacional Censo 2017 de población y viviendas por CCPP.

El archivo institucional ``BD_censo2017.xlsx`` contiene los totales
``POBTOTAL`` y ``VIVTOTAL``.  El segundo es el total de viviendas censadas,
no el subconjunto de viviendas ocupadas con personas presentes; por eso se
guarda en ``CentroPoblado.viviendas`` y no se usa como denominador de agua,
saneamiento o NBI.
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.models import CentroPoblado, CentroPobladoCenso2017
from apps.ingestion.loaders import integer, value


SOURCE = "https://www.inei.gob.pe/estadisticas/censos/"
BATCH_SIZE = 1000


def ccpp_code(raw: object) -> str | None:
    """Normaliza el ID CCPP a diez caracteres, preservando ceros iniciales."""
    code = integer(raw)
    return str(code).zfill(10) if code is not None else None


def batches(items: list, size: int = BATCH_SIZE):
    for start in range(0, len(items), size):
        yield items[start:start + size]


class Command(BaseCommand):
    help = "Carga POBTOTAL y VIVTOTAL de BD_censo2017.xlsx por ID_CCPP."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=Path, required=True, help="Archivo BD_censo2017.xlsx del INEI.")
        parser.add_argument("--sheet", default="ccppcenso2017", help="Hoja con el padrón nacional.")
        parser.add_argument("--limit", type=int, default=0, help="Limita filas para una prueba; 0 carga todo.")
        parser.add_argument("--dry-run", action="store_true", help="Valida cobertura sin escribir en la base.")
        parser.add_argument("--skip-missing", action="store_true", help="Omite códigos ausentes en el catálogo local.")

    def handle(self, *args, **options):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - protegido por requirements
            raise CommandError("Falta openpyxl; reconstruya el contenedor de aplicación.") from exc

        path: Path = options["file"]
        if not path.exists():
            raise CommandError(f"No existe el archivo: {path}")
        if path.suffix.lower() != ".xlsx":
            raise CommandError("El cargador requiere un archivo .xlsx de Censo 2017.")
        if options["limit"] < 0:
            raise CommandError("--limit no puede ser negativo")

        workbook = load_workbook(path, read_only=True, data_only=True)
        if options["sheet"] not in workbook.sheetnames:
            raise CommandError(f"No existe la hoja {options['sheet']!r}. Disponibles: {', '.join(workbook.sheetnames)}")
        sheet = workbook[options["sheet"]]
        rows = sheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if not headers:
            raise CommandError("La hoja seleccionada no tiene encabezados.")
        headers = [str(item).strip() if item is not None else "" for item in headers]

        catalog = {
            item.codigo_inei: item
            for item in CentroPoblado.objects.only("id", "codigo_inei", "poblacion", "viviendas", "anio_referencia")
        }
        profiles = {
            item.centro_poblado_id: item
            for item in CentroPobladoCenso2017.objects.only(
                "id", "centro_poblado_id", "anio_censo", "nivel_geografico", "poblacion_censada",
                "raw_variables", "fuente"
            )
        }

        centers_to_update: list[CentroPoblado] = []
        profiles_to_update: list[CentroPobladoCenso2017] = []
        profiles_to_create: list[CentroPobladoCenso2017] = []
        seen: set[str] = set()
        missing: list[str] = []
        invalid = 0
        loaded = 0

        for index, values in enumerate(rows, start=1):
            if options["limit"] and index > options["limit"]:
                break
            row = dict(zip(headers, values, strict=False))
            code = ccpp_code(value(row, "ID_CCPP", "codigo_inei", "codigo_ccpp"))
            population = integer(value(row, "POBTOTAL", "poblacion", "poblacion_censada"))
            dwellings = integer(value(row, "VIVTOTAL", "viviendas"))
            if code is None or population is None or dwellings is None:
                invalid += 1
                continue
            if code in seen:
                raise CommandError(f"ID_CCPP duplicado en Excel: {code}")
            seen.add(code)
            center = catalog.get(code)
            if center is None:
                missing.append(code)
                continue
            center.poblacion = population
            center.viviendas = dwellings
            center.anio_referencia = 2017
            centers_to_update.append(center)

            profile = profiles.get(center.pk)
            if profile is None:
                profiles_to_create.append(CentroPobladoCenso2017(
                    centro_poblado=center,
                    anio_censo=2017,
                    nivel_geografico="CENTRO_POBLADO",
                    poblacion_censada=population,
                    raw_variables={"catalogo_censo_2017": {"ID_CCPP": code, "POBTOTAL": population, "VIVTOTAL": dwellings}},
                    fuente=SOURCE,
                ))
            else:
                profile.anio_censo = 2017
                profile.nivel_geografico = profile.nivel_geografico or "CENTRO_POBLADO"
                profile.poblacion_censada = population
                if not profile.fuente:
                    profile.fuente = SOURCE
                profiles_to_update.append(profile)
            loaded += 1

        if missing and not options["skip_missing"]:
            example = ", ".join(missing[:10])
            raise CommandError(
                f"{len(missing)} códigos del Excel no existen en el catálogo local (ej.: {example}). "
                "Use --skip-missing solo si esta diferencia fue validada."
            )
        self.stdout.write(
            f"Excel: {len(seen)} códigos válidos; {loaded} vinculados; {len(missing)} ausentes; {invalid} filas inválidas."
        )
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Validación completada; no se realizaron cambios."))
            return

        # Se confirma cada lote: la carga completa no conserva un bloqueo de
        # 95 mil filas y puede monitorearse sin duplicar procesos.
        for batch in batches(centers_to_update):
            with transaction.atomic():
                CentroPoblado.objects.bulk_update(
                    batch, ["poblacion", "viviendas", "anio_referencia"], batch_size=BATCH_SIZE
                )
        for batch in batches(profiles_to_create):
            with transaction.atomic():
                CentroPobladoCenso2017.objects.bulk_create(batch, batch_size=BATCH_SIZE)
        for batch in batches(profiles_to_update):
            with transaction.atomic():
                CentroPobladoCenso2017.objects.bulk_update(
                    batch, ["anio_censo", "nivel_geografico", "poblacion_censada", "fuente"], batch_size=BATCH_SIZE
                )
        self.stdout.write(self.style.SUCCESS(
            f"Censo 2017 Excel: {len(centers_to_update)} CCPP actualizados; "
            f"{len(profiles_to_create)} perfiles creados; {len(profiles_to_update)} perfiles actualizados."
        ))
