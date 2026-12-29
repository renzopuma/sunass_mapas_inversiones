from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core.models import CentroPoblado, CentroPobladoCenso2017
from apps.ingestion.loaders import integer, iter_rows, json_object, number, value


PROFILE_FIELDS = (
    "viviendas_ocupantes_presentes", "hogares_particulares_ocupantes_presentes", "poblacion_censada",
    "viviendas_agua_respuesta", "viviendas_continuidad_respuesta", "viviendas_saneamiento_respuesta", "hogares_nbi_evaluables",
    "personas_25mas_educacion_respuesta", "agua_red_publica_pct", "agua_red_publica_dentro_pct",
    "agua_red_publica_fuera_pct", "agua_pilon_pct", "agua_fuera_red_pct", "agua_servicio_diario_pct",
    "desague_red_publica_pct", "saneamiento_alternativo_pct", "sin_disposicion_sanitaria_pct",
    "nbi_poblacion_al_menos_una_pct", "nbi_poblacion_dos_o_mas_pct", "nbi_hogares_vivienda_inadecuada_pct",
    "nbi_hogares_hacinamiento_pct", "nbi_hogares_saneamiento_pct", "nbi_hogares_inasistencia_escolar_pct",
    "nbi_hogares_dependencia_economica_pct", "educacion_promedio_anios_25mas", "educacion_baja_25mas_pct",
)
INTEGER_FIELDS = {field for field in PROFILE_FIELDS if field.endswith("respuesta") or field.endswith("evaluables") or field in {"poblacion_censada", "viviendas_ocupantes_presentes", "hogares_particulares_ocupantes_presentes"}}


def percentage(numerator, denominator):
    numerator = number(numerator)
    denominator = number(denominator)
    if numerator is None or denominator in (None, 0):
        return None
    return round(100 * numerator / denominator, 6)


class Command(BaseCommand):
    help = "Carga perfiles agregados definitivos del Censo 2017/REDATAM por centro poblado."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=Path, required=True, help="CSV, JSON o exportación GeoJSON agregada.")
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--source", default="https://censos2017.inei.gob.pe/redatam/")
        parser.add_argument("--skip-missing", action="store_true", help="Omite códigos no cargados en el catálogo CP.")

    def handle(self, *args, **options):
        if options["limit"] < 0:
            raise CommandError("--limit no puede ser negativo")
        created = updated = skipped = 0
        for index, row in enumerate(iter_rows(options["file"]), start=1):
            if options["limit"] and index > options["limit"]:
                break
            code = value(row, "codigo_inei", "codigo_ccpp", "ccpp", "codigo_centro_poblado", "id_ccpp")
            cp = CentroPoblado.objects.filter(codigo_inei=str(code).strip()).first() if code not in (None, "") else None
            if cp is None:
                if options["skip_missing"]:
                    skipped += 1
                    continue
                raise CommandError(f"El código censal no existe en el catálogo: {code!r}")
            defaults = {}
            for field in PROFILE_FIELDS:
                raw = value(row, field)
                if raw in (None, ""):
                    raw = value(row, field.upper())
                defaults[field] = integer(raw) if field in INTEGER_FIELDS else number(raw)
            # El denominador de los componentes NBI es el hogar particular.
            # Cuando la extracción no lo trae como columna explícita, el total
            # de hogares particulares con ocupantes presentes es el sustituto
            # auditable disponible. No se deriva ningún porcentaje NBI con él.
            if defaults["hogares_nbi_evaluables"] is None:
                defaults["hogares_nbi_evaluables"] = defaults[
                    "hogares_particulares_ocupantes_presentes"
                ]
            denominator = value(row, "viviendas_agua_respuesta", "viviendas_ocupantes_presentes")
            if defaults.get("agua_red_publica_pct") is None:
                defaults["agua_red_publica_pct"] = percentage(value(row, "agua_red_publica_n"), denominator)
            if defaults.get("agua_servicio_diario_pct") is None:
                continuity_denominator = value(row, "viviendas_continuidad_respuesta", "viviendas_ocupantes_presentes")
                defaults["agua_servicio_diario_pct"] = percentage(value(row, "agua_servicio_diario_n"), continuity_denominator)
            sanitation_denominator = value(row, "viviendas_saneamiento_respuesta", "viviendas_ocupantes_presentes")
            if defaults.get("desague_red_publica_pct") is None:
                defaults["desague_red_publica_pct"] = percentage(value(row, "desague_red_publica_n"), sanitation_denominator)
            defaults.update({
                "nivel_geografico": str(value(row, "nivel_geografico", "nivel") or "CENTRO_POBLADO_RURAL"),
                "anio_censo": 2017,
                "distribucion_agua": json_object(value(row, "distribucion_agua")),
                "distribucion_servicio_higienico": json_object(value(row, "distribucion_servicio_higienico", "distribucion_saneamiento")),
                "raw_variables": row,
                "fuente": options["source"],
            })
            _, was_created = CentroPobladoCenso2017.objects.update_or_create(centro_poblado=cp, defaults=defaults)
            created += int(was_created)
            updated += int(not was_created)
        self.stdout.write(self.style.SUCCESS(f"Perfiles Censo 2017: {created} nuevos, {updated} actualizados, {skipped} omitidos."))
