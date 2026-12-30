"""Cargador streaming binario de alto rendimiento para CSV MEF Gasto Saneamiento (28 GB).

Esquema real verificado (2024-Gasto.csv, 2025-Gasto-Mensual.csv, 2026-Gasto-Mensual.csv):
- 63 columnas entrecomilladas UTF-8 CRLF.
- FUNCION='18' / FUNCION_NOMBRE='SANEAMIENTO'.
- MES_EJE=0 concentra MONTO_PIA y MONTO_PIM (DEVENGADO=0).
- MES_EJE=1..12 concentra MONTO_DEVENGADO y MONTO_GIRADO (PIA=0, PIM=0).
  -> El consolidado anual es la suma directa sobre MES_EJE IN (0..12).
- No existe columna única UBIGEO:
  -> cod_ubi = DEPARTAMENTO_EJECUTORA(2) + PROVINCIA_EJECUTORA(2) + DISTRITO_EJECUTORA(2).
  -> departamento_meta = DEPARTAMENTO_META(2) para rollups departamentales Nacional/Regional.
"""

from __future__ import annotations

import csv
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from apps.trass.models import (
    MefSaneamientoDistritalAnual,
    MefSaneamientoMensual,
    TrassSyncRun,
)

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = (
    "ANO_EJE",
    "MES_EJE",
    "NIVEL_GOBIERNO",
    "DEPARTAMENTO_EJECUTORA",
    "DEPARTAMENTO_EJECUTORA_NOMBRE",
    "PROVINCIA_EJECUTORA",
    "PROVINCIA_EJECUTORA_NOMBRE",
    "DISTRITO_EJECUTORA",
    "DISTRITO_EJECUTORA_NOMBRE",
    "TIPO_ACT_PROY",
    "PRODUCTO_PROYECTO",
    "FUNCION",
    "FUNCION_NOMBRE",
    "DEPARTAMENTO_META",
    "DEPARTAMENTO_META_NOMBRE",
    "MONTO_PIA",
    "MONTO_PIM",
    "MONTO_CERTIFICADO",
    "MONTO_DEVENGADO",
    "MONTO_GIRADO",
)

_YEAR_FILE_RE = re.compile(r"^(\d{4})-Gasto.*\.csv$", re.IGNORECASE)
_FAST_NEEDLES = (b'"18","SANEAMIENTO"', b"18,SANEAMIENTO")


def _to_decimal(raw: str) -> Decimal:
    text = raw.strip()
    if not text:
        return Decimal("0")
    try:
        return Decimal(text).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _zfill2(raw: str) -> str:
    text = raw.strip()
    if not text:
        return "00"
    if text.isdigit():
        return text.zfill(2)[-2:]
    return text[:2].upper().zfill(2)


def discover_mef_gasto_files(
    dataset_dir: Path, years: list[int] | None = None
) -> list[Path]:
    """Descubre CSV MEF por año, prefiriendo *-Gasto-Mensual.csv sobre *-Gasto-Diario.csv."""
    if not dataset_dir.exists():
        return []
    candidates: dict[int, list[Path]] = defaultdict(list)
    for entry in sorted(dataset_dir.iterdir()):
        if not entry.is_file():
            continue
        match = _YEAR_FILE_RE.match(entry.name)
        if not match:
            continue
        year = int(match.group(1))
        if years and year not in years:
            continue
        candidates[year].append(entry)

    selected: list[Path] = []
    for year in sorted(candidates):
        files = candidates[year]
        mensual = [p for p in files if "mensual" in p.name.lower()]
        non_diario = [p for p in files if "diario" not in p.name.lower()]
        if mensual:
            selected.append(mensual[0])
        elif non_diario:
            selected.append(non_diario[0])
        else:
            selected.append(files[0])
    return selected


def validate_dictionary_if_present(dataset_dir: Path, header: list[str]) -> list[str]:
    """Valida las columnas requeridas y contrasta contra Gastos_Diccionario.csv si existe."""
    header_set = {c.strip().upper() for c in header}
    missing = [col for col in REQUIRED_COLUMNS if col not in header_set]
    if missing:
        raise ValueError(f"Faltan columnas requeridas en CSV MEF: {', '.join(missing)}")

    dict_path = dataset_dir / "Gastos_Diccionario.csv"
    if not dict_path.exists():
        return []
    dict_vars: list[str] = []
    with open(dict_path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            var = (row.get("VARIABLE") or "").strip().upper()
            if var:
                dict_vars.append(var)
    unknown = [c for c in REQUIRED_COLUMNS if dict_vars and c not in dict_vars]
    if unknown:
        logger.warning("Columnas no listadas en Gastos_Diccionario.csv: %s", unknown)
    return dict_vars


@dataclass
class _AggBucket:
    departamento_meta_nombre: str = ""
    departamento_ejecutora_nombre: str = ""
    provincia_ejecutora_nombre: str = ""
    distrito_ejecutora_nombre: str = ""
    pia: Decimal = Decimal("0")
    pim: Decimal = Decimal("0")
    certificado: Decimal = Decimal("0")
    devengado: Decimal = Decimal("0")
    girado: Decimal = Decimal("0")
    proyectos: set[str] = field(default_factory=set)


def stream_aggregate_mef_saneamiento(
    csv_path: Path,
    *,
    progress_every: int = 2_000_000,
) -> tuple[dict[tuple[int, int, str, str, str, str], _AggBucket], dict[str, int]]:
    """Escanea el CSV en streaming binario filtrando FUNCION='18' ('SANEAMIENTO')."""
    agg: dict[tuple[int, int, str, str, str, str], _AggBucket] = {}
    stats = {"lines_scanned": 0, "candidate_lines": 0, "matched_saneamiento": 0, "skipped_bad": 0}

    with open(csv_path, "rb") as fh:
        header_raw = fh.readline()
        if not header_raw:
            return agg, stats
        header_text = header_raw.decode("utf-8-sig", errors="replace").strip()
        header = [c.strip().upper() for c in next(csv.reader([header_text]))]
        col_idx = {name: i for i, name in enumerate(header)}
        missing = [c for c in REQUIRED_COLUMNS if c not in col_idx]
        if missing:
            raise ValueError(f"{csv_path.name}: faltan columnas {missing}")

        idx_ano = col_idx["ANO_EJE"]
        idx_mes = col_idx["MES_EJE"]
        idx_niv = col_idx["NIVEL_GOBIERNO"]
        idx_dep_e = col_idx["DEPARTAMENTO_EJECUTORA"]
        idx_dep_en = col_idx["DEPARTAMENTO_EJECUTORA_NOMBRE"]
        idx_prv_e = col_idx["PROVINCIA_EJECUTORA"]
        idx_prv_en = col_idx["PROVINCIA_EJECUTORA_NOMBRE"]
        idx_dst_e = col_idx["DISTRITO_EJECUTORA"]
        idx_dst_en = col_idx["DISTRITO_EJECUTORA_NOMBRE"]
        idx_tipo = col_idx["TIPO_ACT_PROY"]
        idx_proy = col_idx["PRODUCTO_PROYECTO"]
        idx_fun = col_idx["FUNCION"]
        idx_fun_n = col_idx["FUNCION_NOMBRE"]
        idx_dep_m = col_idx["DEPARTAMENTO_META"]
        idx_dep_mn = col_idx["DEPARTAMENTO_META_NOMBRE"]
        idx_pia = col_idx["MONTO_PIA"]
        idx_pim = col_idx["MONTO_PIM"]
        idx_cer = col_idx["MONTO_CERTIFICADO"]
        idx_dev = col_idx["MONTO_DEVENGADO"]
        idx_gir = col_idx["MONTO_GIRADO"]
        min_len = max(col_idx[c] for c in REQUIRED_COLUMNS) + 1

        n1, n2 = _FAST_NEEDLES
        for raw_line in fh:
            stats["lines_scanned"] += 1
            if progress_every and stats["lines_scanned"] % progress_every == 0:
                logger.info(
                    "%s: %d líneas escaneadas (%d saneamiento)",
                    csv_path.name,
                    stats["lines_scanned"],
                    stats["matched_saneamiento"],
                )
            if n1 not in raw_line and n2 not in raw_line:
                continue
            stats["candidate_lines"] += 1
            try:
                row = next(csv.reader([raw_line.decode("utf-8", errors="replace")]))
            except Exception:
                stats["skipped_bad"] += 1
                continue
            if len(row) < min_len:
                stats["skipped_bad"] += 1
                continue
            if row[idx_fun].strip() != "18" or "SANEAMIENTO" not in row[idx_fun_n].upper():
                continue

            try:
                ano = int(row[idx_ano].strip())
                mes = int(row[idx_mes].strip())
            except ValueError:
                stats["skipped_bad"] += 1
                continue

            dep_e = _zfill2(row[idx_dep_e])
            prv_e = _zfill2(row[idx_prv_e])
            dst_e = _zfill2(row[idx_dst_e])
            cod_ubi = f"{dep_e}{prv_e}{dst_e}"
            dep_meta = _zfill2(row[idx_dep_m])
            nivel = row[idx_niv].strip().upper()[:2] or "M"
            tipo = row[idx_tipo].strip()[:2] or "3"

            key = (ano, mes, cod_ubi, dep_meta, nivel, tipo)
            bucket = agg.get(key)
            if bucket is None:
                bucket = _AggBucket(
                    departamento_meta_nombre=row[idx_dep_mn].strip().upper()[:80],
                    departamento_ejecutora_nombre=row[idx_dep_en].strip().upper()[:80],
                    provincia_ejecutora_nombre=row[idx_prv_en].strip().upper()[:80],
                    distrito_ejecutora_nombre=row[idx_dst_en].strip().upper()[:80],
                )
                agg[key] = bucket

            bucket.pia += _to_decimal(row[idx_pia])
            bucket.pim += _to_decimal(row[idx_pim])
            bucket.certificado += _to_decimal(row[idx_cer])
            bucket.devengado += _to_decimal(row[idx_dev])
            bucket.girado += _to_decimal(row[idx_gir])
            if tipo == "2":
                cui = row[idx_proy].strip()
                if cui:
                    bucket.proyectos.add(cui)
            stats["matched_saneamiento"] += 1

    return agg, stats


def rebuild_anual_from_mensual(years: list[int] | None = None) -> int:
    """Reconstruye MefSaneamientoDistritalAnual sumando MES_EJE IN (0..12)."""
    qs = MefSaneamientoMensual.objects.all()
    if years:
        qs = qs.filter(ano_eje__in=years)

    annual_agg: dict[tuple[int, str, str, str, str], dict] = {}
    for row in qs.iterator(chunk_size=5000):
        key = (
            row.ano_eje,
            row.cod_ubi,
            row.departamento_meta,
            row.nivel_gobierno,
            row.tipo_act_proy,
        )
        entry = annual_agg.get(key)
        if entry is None:
            entry = {
                "departamento_meta_nombre": row.departamento_meta_nombre,
                "departamento_ejecutora_nombre": row.departamento_ejecutora_nombre,
                "provincia_ejecutora_nombre": row.provincia_ejecutora_nombre,
                "distrito_ejecutora_nombre": row.distrito_ejecutora_nombre,
                "pia": Decimal("0"),
                "pim": Decimal("0"),
                "certificado": Decimal("0"),
                "devengado": Decimal("0"),
                "girado": Decimal("0"),
                "ultimo_mes_cargado": row.mes_eje,
                "num_proyectos": row.num_proyectos,
            }
            annual_agg[key] = entry
        entry["pia"] += row.pia
        entry["pim"] += row.pim
        entry["certificado"] += row.certificado
        entry["devengado"] += row.devengado
        entry["girado"] += row.girado
        if row.mes_eje > entry["ultimo_mes_cargado"]:
            entry["ultimo_mes_cargado"] = row.mes_eje
        if row.num_proyectos > entry["num_proyectos"]:
            entry["num_proyectos"] = row.num_proyectos

    objs = [
        MefSaneamientoDistritalAnual(
            ano_eje=k[0],
            cod_ubi=k[1],
            departamento_meta=k[2],
            nivel_gobierno=k[3],
            tipo_act_proy=k[4],
            **vals,
        )
        for k, vals in annual_agg.items()
    ]

    with transaction.atomic():
        del_qs = MefSaneamientoDistritalAnual.objects.all()
        if years:
            del_qs = del_qs.filter(ano_eje__in=years)
        del_qs.delete()
        if objs:
            MefSaneamientoDistritalAnual.objects.bulk_create(objs, batch_size=2000)
    return len(objs)


def import_mef_saneamiento_files(
    files: list[Path],
    dataset_dir: Path,
) -> TrassSyncRun:
    """Ejecuta la importación streaming e idempotente de archivos MEF."""
    run = TrassSyncRun.objects.create(
        module="mef_gasto",
        status="RUNNING",
        params={"dataset_dir": str(dataset_dir), "files": [f.name for f in files]},
    )
    if not files:
        run.status = "SKIPPED"
        run.finished_at = timezone.now()
        run.summary = {"message": f"No se encontraron archivos CSV MEF en {dataset_dir}"}
        run.save()
        return run

    total_scanned = 0
    total_matched = 0
    total_upserted = 0
    years_touched: set[int] = set()
    per_file_summary: dict[str, dict] = {}

    try:
        for csv_path in files:
            with open(csv_path, "rb") as fh:
                first = fh.readline().decode("utf-8-sig", errors="replace").strip()
            if first:
                header = next(csv.reader([first]))
                validate_dictionary_if_present(dataset_dir, header)

            agg, stats = stream_aggregate_mef_saneamiento(csv_path)
            total_scanned += stats["lines_scanned"]
            total_matched += stats["matched_saneamiento"]

            # Track distinct CUIs per annual key to avoid double counting across months
            annual_cui_count: dict[tuple[int, str, str, str, str], set[str]] = defaultdict(set)
            file_years = sorted({k[0] for k in agg})
            years_touched.update(file_years)

            mensual_objs: list[MefSaneamientoMensual] = []
            for key, bucket in agg.items():
                ano, mes, cod_ubi, dep_meta, nivel, tipo = key
                if tipo == "2" and bucket.proyectos:
                    annual_cui_count[(ano, cod_ubi, dep_meta, nivel, tipo)].update(bucket.proyectos)
                mensual_objs.append(
                    MefSaneamientoMensual(
                        ano_eje=ano,
                        mes_eje=mes,
                        cod_ubi=cod_ubi,
                        departamento_meta=dep_meta,
                        departamento_meta_nombre=bucket.departamento_meta_nombre,
                        departamento_ejecutora_nombre=bucket.departamento_ejecutora_nombre,
                        provincia_ejecutora_nombre=bucket.provincia_ejecutora_nombre,
                        distrito_ejecutora_nombre=bucket.distrito_ejecutora_nombre,
                        nivel_gobierno=nivel,
                        tipo_act_proy=tipo,
                        pia=bucket.pia,
                        pim=bucket.pim,
                        certificado=bucket.certificado,
                        devengado=bucket.devengado,
                        girado=bucket.girado,
                        num_proyectos=len(bucket.proyectos),
                        archivo_fuente=csv_path.name,
                    )
                )

            with transaction.atomic():
                if file_years:
                    MefSaneamientoMensual.objects.filter(ano_eje__in=file_years).delete()
                if mensual_objs:
                    MefSaneamientoMensual.objects.bulk_create(mensual_objs, batch_size=2000)

            annual_count = rebuild_anual_from_mensual(file_years)
            # Update exact distinct CUI counts on annual rows for proyectos
            if annual_cui_count:
                updates = []
                rows_map = {
                    (r.ano_eje, r.cod_ubi, r.departamento_meta, r.nivel_gobierno, r.tipo_act_proy): r
                    for r in MefSaneamientoDistritalAnual.objects.filter(
                        ano_eje__in=file_years, tipo_act_proy="2"
                    )
                }
                for akey, cuis in annual_cui_count.items():
                    obj = rows_map.get(akey)
                    if obj and obj.num_proyectos != len(cuis):
                        obj.num_proyectos = len(cuis)
                        updates.append(obj)
                if updates:
                    MefSaneamientoDistritalAnual.objects.bulk_update(
                        updates, ["num_proyectos"], batch_size=1000
                    )

            total_upserted += len(mensual_objs)
            per_file_summary[csv_path.name] = {
                **stats,
                "mensual_rows": len(mensual_objs),
                "anual_rows": annual_count,
                "years": file_years,
            }

        run.status = "OK"
        run.rows_fetched = total_matched
        run.rows_upserted = total_upserted
        run.summary = {
            "total_lines_scanned": total_scanned,
            "total_saneamiento_rows": total_matched,
            "years": sorted(years_touched),
            "files": per_file_summary,
        }
        run.finished_at = timezone.now()
        run.save()
        return run
    except Exception as exc:
        run.status = "ERROR"
        run.error_message = str(exc)
        run.finished_at = timezone.now()
        run.save()
        raise
