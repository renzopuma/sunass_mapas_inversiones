"""Agrega microdatos CPV 2017 de vivienda y hogar al nivel CCPP.

Los archivos Stata se leen por bloques para no cargar sus casi 2.3 GB en
memoria. Se consideran únicamente viviendas ocupadas con personas presentes
(``c2_p2 == 1``), que es el universo que responde agua y saneamiento.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.models import CentroPoblado, CentroPobladoCenso2017


SOURCE = "https://www.inei.gob.pe/estadisticas/censos/"
CHUNK_SIZE = 100_000
VIVIENDA_COLUMNS = [
    "ccdd", "ccpp", "ccdi", "codccpp", "c2_p2", "c2_p6", "c2_p7", "c2_p10",
]
HOGAR_COLUMNS = ["ccdd", "ccpp", "ccdi", "codccpp", "t_total"]


def ccpp_code(row) -> str | None:
    """Forma el identificador CCPP nacional: dd+pp+di+ccpp."""
    try:
        parts = [str(row[key]).strip() for key in ("ccdd", "ccpp", "ccdi", "codccpp")]
    except (KeyError, TypeError):
        return None
    if any(not part or part.lower() == "nan" for part in parts):
        return None
    if not (parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit() and parts[3].isdigit()):
        return None
    return f"{int(parts[0]):02d}{int(parts[1]):02d}{int(parts[2]):02d}{int(parts[3]):04d}"


def percent(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100 / denominator, 4) if denominator else None


def add_counts(target, series, prefix: str) -> None:
    """Acumula conteos agrupados sin iterar los registros Stata uno a uno."""
    for code, count in series.value_counts().items():
        target[str(code)][prefix] += int(count)


def add_category_counts(target, frame, column: str, prefix: str) -> None:
    valid = frame.dropna(subset=[column])
    if valid.empty:
        return
    for (code, category), count in valid.groupby(["_code", column], sort=False).size().items():
        target[str(code)][f"{prefix}_{int(category)}"] += int(count)


class Command(BaseCommand):
    help = "Carga agua, continuidad y saneamiento del microdato CPV 2017 por CCPP."

    def add_arguments(self, parser):
        parser.add_argument("--viviendas", type=Path, required=True, help="Archivo cpv2017_viv_2708_.dta.")
        parser.add_argument("--hogares", type=Path, help="Archivo cpv2017_hog_2708.dta para conteo complementario.")
        parser.add_argument("--chunk-size", type=int, default=CHUNK_SIZE)
        parser.add_argument("--limit-rows", type=int, default=0, help="Limita filas de cada archivo para una prueba; 0 procesa todo.")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--skip-missing", action="store_true")

    def handle(self, *args, **options):
        try:
            import pandas as pd
        except ImportError as exc:  # pragma: no cover
            raise CommandError("Falta pandas; reconstruya el contenedor de aplicación.") from exc

        vivienda_path: Path = options["viviendas"]
        hogar_path: Path | None = options["hogares"]
        if not vivienda_path.is_file():
            raise CommandError(f"No existe el archivo de viviendas: {vivienda_path}")
        if hogar_path and not hogar_path.is_file():
            raise CommandError(f"No existe el archivo de hogares: {hogar_path}")
        if options["chunk_size"] < 1 or options["limit_rows"] < 0:
            raise CommandError("--chunk-size debe ser mayor que cero y --limit-rows no puede ser negativo")

        # Por CCPP: ocupadas, respuesta agua, categorías agua, respuesta
        # continuidad, diario, respuesta saneamiento y categorías saneamiento.
        stats = defaultdict(lambda: defaultdict(int))
        invalid = 0
        rows = 0
        reader = pd.read_stata(
            vivienda_path, columns=VIVIENDA_COLUMNS, convert_categoricals=False,
            chunksize=options["chunk_size"],
        )
        for chunk in reader:
            if options["limit_rows"]:
                chunk = chunk.iloc[:max(0, options["limit_rows"] - rows)]
            if chunk.empty:
                break
            rows += len(chunk)
            code_columns = [chunk[column].astype("string").str.strip() for column in ("ccdd", "ccpp", "ccdi", "codccpp")]
            valid_code = code_columns[0].str.fullmatch(r"\d+").fillna(False)
            for column in code_columns[1:]:
                valid_code &= column.str.fullmatch(r"\d+").fillna(False)
            invalid += int((~valid_code).sum())
            chunk = chunk.loc[valid_code].copy()
            chunk["_code"] = (
                code_columns[0].loc[valid_code].str.zfill(2)
                + code_columns[1].loc[valid_code].str.zfill(2)
                + code_columns[2].loc[valid_code].str.zfill(2)
                + code_columns[3].loc[valid_code].str.zfill(4)
            )
            occupied = chunk.loc[chunk["c2_p2"] == 1]
            add_counts(stats, occupied["_code"], "occupied")
            add_counts(stats, occupied.loc[occupied["c2_p6"].notna(), "_code"], "water_answer")
            add_category_counts(stats, occupied, "c2_p6", "water")
            add_counts(stats, occupied.loc[occupied["c2_p7"].notna(), "_code"], "continuity_answer")
            add_counts(stats, occupied.loc[occupied["c2_p7"] == 1, "_code"], "continuity_daily")
            add_counts(stats, occupied.loc[occupied["c2_p10"].notna(), "_code"], "sanitation_answer")
            add_category_counts(stats, occupied, "c2_p10", "sanitation")
            if options["limit_rows"] and rows >= options["limit_rows"]:
                break

        household_counts: dict[str, int] = defaultdict(int)
        household_rows = 0
        if hogar_path:
            reader = pd.read_stata(
                hogar_path, columns=HOGAR_COLUMNS, convert_categoricals=False,
                chunksize=options["chunk_size"],
            )
            for chunk in reader:
                if options["limit_rows"]:
                    chunk = chunk.iloc[:max(0, options["limit_rows"] - household_rows)]
                if chunk.empty:
                    break
                household_rows += len(chunk)
                code_columns = [chunk[column].astype("string").str.strip() for column in ("ccdd", "ccpp", "ccdi", "codccpp")]
                valid_code = code_columns[0].str.fullmatch(r"\d+").fillna(False)
                for column in code_columns[1:]:
                    valid_code &= column.str.fullmatch(r"\d+").fillna(False)
                valid = chunk.loc[valid_code & chunk["t_total"].notna()].copy()
                valid["_code"] = (
                    code_columns[0].loc[valid.index].str.zfill(2)
                    + code_columns[1].loc[valid.index].str.zfill(2)
                    + code_columns[2].loc[valid.index].str.zfill(2)
                    + code_columns[3].loc[valid.index].str.zfill(4)
                )
                for code, count in valid["_code"].value_counts().items():
                    household_counts[str(code)] += int(count)
                if options["limit_rows"] and household_rows >= options["limit_rows"]:
                    break

        catalog = {
            cp.codigo_inei: cp.id
            for cp in CentroPoblado.objects.only("id", "codigo_inei")
        }
        profiles = {
            item.centro_poblado_id: item
            for item in CentroPobladoCenso2017.objects.all()
        }
        updates: list[CentroPobladoCenso2017] = []
        creates: list[CentroPobladoCenso2017] = []
        missing = []
        for code, entry in stats.items():
            cp_id = catalog.get(code)
            if cp_id is None:
                missing.append(code)
                continue
            water_total = entry["water_answer"]
            sanitation_total = entry["sanitation_answer"]
            continuity_total = entry["continuity_answer"]
            water_distribution = {str(value): entry[f"water_{value}"] for value in range(1, 11) if entry[f"water_{value}"]}
            sanitation_distribution = {str(value): entry[f"sanitation_{value}"] for value in range(1, 9) if entry[f"sanitation_{value}"]}
            values = {
                "viviendas_ocupantes_presentes": entry["occupied"],
                "hogares_particulares_ocupantes_presentes": household_counts.get(code) or None,
                "viviendas_agua_respuesta": water_total,
                "viviendas_continuidad_respuesta": continuity_total,
                "viviendas_saneamiento_respuesta": sanitation_total,
                "agua_red_publica_pct": percent(entry["water_1"] + entry["water_2"], water_total),
                "agua_red_publica_dentro_pct": percent(entry["water_1"], water_total),
                "agua_red_publica_fuera_pct": percent(entry["water_2"], water_total),
                "agua_pilon_pct": percent(entry["water_3"], water_total),
                "agua_fuera_red_pct": percent(sum(entry[f"water_{item}"] for item in (4, 5, 6, 7, 8, 10)), water_total),
                "agua_servicio_diario_pct": percent(entry["continuity_daily"], continuity_total),
                "desague_red_publica_pct": percent(entry["sanitation_1"] + entry["sanitation_2"], sanitation_total),
                "saneamiento_alternativo_pct": percent(entry["sanitation_3"] + entry["sanitation_4"], sanitation_total),
                # Pozo ciego/negro es una disposición existente; río/acequia y
                # campo abierto son las categorías sin disposición sanitaria.
                "sin_disposicion_sanitaria_pct": percent(entry["sanitation_6"] + entry["sanitation_7"], sanitation_total),
                "distribucion_agua": water_distribution,
                "distribucion_servicio_higienico": sanitation_distribution,
            }
            raw = {
                "microdato_cpv2017": {
                    "archivo_viviendas": vivienda_path.name,
                    "archivo_hogares": hogar_path.name if hogar_path else None,
                    "universo_viviendas": "c2_p2=1 (ocupada, con personas presentes)",
                    "codigos_agua": water_distribution,
                    "codigos_saneamiento": sanitation_distribution,
                }
            }
            profile = profiles.get(cp_id)
            if profile is None:
                creates.append(CentroPobladoCenso2017(
                    centro_poblado_id=cp_id, anio_censo=2017, nivel_geografico="CENTRO_POBLADO",
                    fuente=SOURCE, raw_variables=raw, **values,
                ))
            else:
                for field, value in values.items():
                    setattr(profile, field, value)
                profile.anio_censo = 2017
                profile.nivel_geografico = profile.nivel_geografico or "CENTRO_POBLADO"
                profile.fuente = SOURCE
                profile.raw_variables = {**(profile.raw_variables or {}), **raw}
                updates.append(profile)

        if missing and not options["skip_missing"]:
            raise CommandError(
                f"{len(missing)} CCPP del microdato no existen localmente (ej.: {', '.join(missing[:10])}). "
                "Use --skip-missing solo después de validar la diferencia."
            )
        self.stdout.write(
            f"Viviendas: {rows} filas; {len(stats)} CCPP; {invalid} códigos inválidos. "
            f"Hogares: {household_rows} filas; {len(household_counts)} CCPP con respuesta. "
            f"Vinculados: {len(updates) + len(creates)}; ausentes: {len(missing)}."
        )
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Validación completada; no se realizaron cambios."))
            return

        fields = [
            "anio_censo", "nivel_geografico", "viviendas_ocupantes_presentes",
            "hogares_particulares_ocupantes_presentes", "viviendas_agua_respuesta",
            "viviendas_continuidad_respuesta", "viviendas_saneamiento_respuesta",
            "agua_red_publica_pct", "agua_red_publica_dentro_pct", "agua_red_publica_fuera_pct",
            "agua_pilon_pct", "agua_fuera_red_pct", "agua_servicio_diario_pct",
            "desague_red_publica_pct", "saneamiento_alternativo_pct", "sin_disposicion_sanitaria_pct",
            "distribucion_agua", "distribucion_servicio_higienico", "raw_variables", "fuente",
        ]
        with transaction.atomic():
            CentroPobladoCenso2017.objects.bulk_create(creates, batch_size=1000)
            CentroPobladoCenso2017.objects.bulk_update(updates, fields, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(
            f"CPV 2017: {len(creates)} perfiles creados; {len(updates)} perfiles actualizados."
        ))
