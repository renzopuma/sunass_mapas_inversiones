"""Carga resultados ambientales ya agregados a centros poblados.

El procesamiento raster ocurre fuera de la base transaccional, por tesela,
cuenca y periodo. Este comando publica solo resultados validados y mantiene el
activo de fuente que permite reproducir cada valor.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.catalog.environmental import ENVIRONMENTAL_INDICATORS
from apps.catalog.models import IndicatorType, IndicatorValue, SourceAsset
from apps.core.models import CentroPoblado
from apps.ingestion.loaders import integer, iter_rows, number, value


def parse_date(raw):
    if isinstance(raw, date):
        return raw
    if raw in (None, ""):
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


class Command(BaseCommand):
    help = "Publica indicadores ambientales agregados por CCPP desde CSV, JSON o GeoJSON."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=Path, required=True)
        parser.add_argument("--source", required=True, help="Ej.: GPM IMERG, Sentinel-2.")
        parser.add_argument("--product", required=True, help="Colección/producto exacto utilizado.")
        parser.add_argument("--source-version", default="", help="Versión de la colección de origen.")
        parser.add_argument("--storage-uri", required=True, help="URI del insumo o compuesto en almacenamiento.")
        parser.add_argument("--process-version", default="water-monitor-pe/phase-5")
        parser.add_argument("--skip-missing", action="store_true")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        records = []
        missing = invalid = 0
        codes = set()
        for row in iter_rows(Path(options["file"])):
            code = value(row, "codigo_inei", "codigo_ccpp", "id_ccpp")
            indicator_code = value(row, "indicator_code", "indicador", "indicator")
            observation_date = parse_date(value(row, "date", "fecha", "periodo"))
            mean_value = number(value(row, "mean_value", "valor", "mean"))
            if not code or not indicator_code or observation_date is None or mean_value is None:
                invalid += 1
                continue
            indicator_code = str(indicator_code).strip().lower()
            if indicator_code not in ENVIRONMENTAL_INDICATORS:
                invalid += 1
                continue
            records.append((str(code).strip(), indicator_code, observation_date, mean_value, row))
            codes.add(str(code).strip())

        found = CentroPoblado.objects.in_bulk(codes, field_name="codigo_inei")
        published = 0
        with transaction.atomic():
            asset, _ = SourceAsset.objects.update_or_create(
                source=options["source"], product=options["product"], version=options["source_version"],
                storage_uri=options["storage_uri"],
                defaults={"status": "PROCESSED", "process_version": options["process_version"],
                          "metadata": {"aggregation": "CCPP", "records_input": len(records)}},
            )
            types = {}
            for code, definition in ENVIRONMENTAL_INDICATORS.items():
                indicator, _ = IndicatorType.objects.update_or_create(code=code, defaults=definition)
                types[code] = indicator
            for cp_code, indicator_code, observation_date, mean_value, row in records:
                cp = found.get(cp_code)
                if cp is None:
                    missing += 1
                    continue
                IndicatorValue.objects.update_or_create(
                    centro_poblado=cp, indicator_type=types[indicator_code],
                    aggregation_scope=str(value(row, "aggregation_scope", "ambito") or "CENTRO_POBLADO").upper(),
                    date=observation_date,
                    defaults={
                        "mean_value": mean_value,
                        "median_value": number(value(row, "median_value", "median")),
                        "std_value": number(value(row, "std_value", "std")),
                        "min_value": number(value(row, "min_value", "min")),
                        "max_value": number(value(row, "max_value", "max")),
                        "sample_count": integer(value(row, "sample_count", "n")),
                        "quality_flag": str(value(row, "quality_flag", "calidad") or ""),
                        "confidence": number(value(row, "confidence", "confianza")),
                        "source_asset": asset,
                    },
                )
                published += 1
            if missing and not options["skip_missing"]:
                raise CommandError(f"{missing} códigos CCPP no existen en el catálogo; use --skip-missing para omitirlos.")
            if options["dry_run"]:
                transaction.set_rollback(True)

        summary = f"Indicadores ambientales: {published} publicados, {missing} CCPP ausentes, {invalid} filas inválidas."
        self.stdout.write(self.style.WARNING("Simulación: " + summary) if options["dry_run"] else self.style.SUCCESS(summary))
