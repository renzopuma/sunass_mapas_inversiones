"""Agrega educación de población CPV 2017 al nivel de centro poblado.

La escolaridad se expresa como proxy de años aprobados: los microdatos guardan
el nivel para educación superior, no cada año aprobado, por lo que la
equivalencia se preserva en ``raw_variables`` y no se confunde con un dato
administrativo exacto.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.models import CentroPoblado, CentroPobladoCenso2017


SOURCE = "https://www.inei.gob.pe/estadisticas/censos/"
COLUMNS = [
    "ccdd", "ccpp", "ccdi", "codccpp", "c5_p4_1", "c5_p13_niv",
    "c5_p13_anio_pri", "c5_p13_anio_sec",
]
YEARS_BY_LEVEL = {1: 0, 2: 0, 6: 12, 7: 14, 8: 14, 9: 16, 10: 18}


def add(target, series, field):
    for code, count in series.items():
        target[str(code)][field] += float(count)


class Command(BaseCommand):
    help = "Carga escolaridad 25+ agregada desde cpv2017_pob_1214.dta."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=Path, required=True)
        parser.add_argument("--chunk-size", type=int, default=100_000)
        parser.add_argument("--limit-rows", type=int, default=0)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--skip-missing", action="store_true")

    def handle(self, *args, **options):
        try:
            import pandas as pd
        except ImportError as exc:  # pragma: no cover
            raise CommandError("Falta pandas; reconstruya el contenedor de aplicación.") from exc
        path = options["file"]
        if not path.is_file():
            raise CommandError(f"No existe el archivo: {path}")
        if options["chunk_size"] < 1 or options["limit_rows"] < 0:
            raise CommandError("--chunk-size debe ser positivo y --limit-rows no puede ser negativo")

        stats = defaultdict(lambda: defaultdict(float))
        rows = invalid = 0
        reader = pd.read_stata(path, columns=COLUMNS, convert_categoricals=False, chunksize=options["chunk_size"])
        for chunk in reader:
            if options["limit_rows"]:
                chunk = chunk.iloc[:max(0, options["limit_rows"] - rows)]
            if chunk.empty:
                break
            rows += len(chunk)
            parts = [chunk[column].astype("string").str.strip() for column in ("ccdd", "ccpp", "ccdi", "codccpp")]
            valid_code = parts[0].str.fullmatch(r"\d+").fillna(False)
            for part in parts[1:]:
                valid_code &= part.str.fullmatch(r"\d+").fillna(False)
            invalid += int((~valid_code).sum())
            data = chunk.loc[valid_code].copy()
            data["_code"] = parts[0].loc[valid_code].str.zfill(2) + parts[1].loc[valid_code].str.zfill(2) + parts[2].loc[valid_code].str.zfill(2) + parts[3].loc[valid_code].str.zfill(4)
            data = data.loc[(data["c5_p4_1"] >= 25) & data["c5_p13_niv"].notna()].copy()
            if data.empty:
                continue
            levels = data["c5_p13_niv"].astype(int)
            years = levels.map(YEARS_BY_LEVEL).astype(float)
            years.loc[levels == 3] = data.loc[levels == 3, "c5_p13_anio_pri"].fillna(0)
            years.loc[levels == 4] = 6 + data.loc[levels == 4, "c5_p13_anio_sec"].fillna(0)
            # Educación básica especial no es comparable en años regulares.
            years.loc[levels == 5] = float("nan")
            data["_years"] = years
            add(stats, data.groupby("_code").size(), "respondents")
            add(stats, data.loc[levels.isin([1, 2, 3])].groupby("_code").size(), "low")
            valid_years = data.dropna(subset=["_years"])
            add(stats, valid_years.groupby("_code")["_years"].sum(), "years_sum")
            add(stats, valid_years.groupby("_code").size(), "years_count")
            if options["limit_rows"] and rows >= options["limit_rows"]:
                break

        catalog = dict(CentroPoblado.objects.values_list("codigo_inei", "id"))
        profiles = {item.centro_poblado_id: item for item in CentroPobladoCenso2017.objects.all()}
        updates, creates, missing = [], [], []
        for code, value in stats.items():
            cp_id = catalog.get(code)
            if not cp_id:
                missing.append(code)
                continue
            respondents = int(value["respondents"])
            payload = {
                "personas_25mas_educacion_respuesta": respondents,
                "educacion_baja_25mas_pct": round(100 * value["low"] / respondents, 4) if respondents else None,
                "educacion_promedio_anios_25mas": round(value["years_sum"] / value["years_count"], 4) if value["years_count"] else None,
            }
            raw = {"microdato_cpv2017_poblacion": {"archivo": path.name, "universo": "personas de 25 años o más con nivel educativo respondido", "anios_educacion": "proxy por máximo nivel y último grado/año aprobado"}}
            profile = profiles.get(cp_id)
            if profile is None:
                creates.append(CentroPobladoCenso2017(centro_poblado_id=cp_id, anio_censo=2017, nivel_geografico="CENTRO_POBLADO", fuente=SOURCE, raw_variables=raw, **payload))
            else:
                for field, field_value in payload.items():
                    setattr(profile, field, field_value)
                profile.raw_variables = {**(profile.raw_variables or {}), **raw}
                profile.fuente = SOURCE
                updates.append(profile)
        if missing and not options["skip_missing"]:
            raise CommandError(f"{len(missing)} CCPP no están en el catálogo (ej.: {', '.join(missing[:10])}).")
        self.stdout.write(f"Población: {rows} filas; {len(stats)} CCPP con educación 25+; {invalid} códigos inválidos; {len(missing)} ausentes.")
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Validación completada; no se realizaron cambios."))
            return
        fields = ["personas_25mas_educacion_respuesta", "educacion_baja_25mas_pct", "educacion_promedio_anios_25mas", "raw_variables", "fuente"]
        with transaction.atomic():
            CentroPobladoCenso2017.objects.bulk_create(creates, batch_size=1000)
            CentroPobladoCenso2017.objects.bulk_update(updates, fields, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(f"Población CPV 2017: {len(creates)} perfiles creados; {len(updates)} actualizados."))
