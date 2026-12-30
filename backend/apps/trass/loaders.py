"""Loaders idempotentes, pre-cálculo analítico y seed demo para apps.trass."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.trass.models import (
    GsfExpedienteFiscalizacion,
    GsfExpedienteSupervision,
    GsfMedidaCorrectiva,
    GsfPoiActividadHistorico,
    MefSaneamientoDistritalAnual,
    MefSaneamientoMensual,
    SupPosCiclo,
    SupPosDetalleEps,
    TrassEps,
    TrassExpediente,
    TrassFallo,
    TrassFocoSemanalDistrito,
    TrassMateriaReclamo,
    TrassMesReclamado,
    TrassMotivoFallo,
    TrassReincidenciaSuministro,
    TrassResolucion,
    TrassSuministro,
    TrassSyncRun,
    TrassTipoAsunto,
    TrassUbigeo,
    TrassUnidad,
)
from apps.trass.oracle_client import (
    SQL_GSF_FISCALIZACION,
    SQL_GSF_MC_DETALLE,
    SQL_GSF_POI_HISTORICO,
    SQL_GSF_SUPERVISION,
    SQL_SUP_POS_CAB,
    SQL_SUP_POS_DET_AGG,
    SQL_TRM_EXPEDIENTES,
    SQL_TRM_FAL,
    SQL_TRM_MAT_REC,
    SQL_TRM_MES_REC,
    SQL_TRM_MOT_FAL,
    SQL_TRM_PRC,
    SQL_TRM_RESOLUCIONES,
    SQL_TRM_RESOLUCIONES_WITH_MOT_FAL,
    SQL_TRM_TIP_ASU,
    SQL_TRM_UBI,
    SQL_TRM_UNI,
    OracleReadOnlyClient,
)
from apps.trass.rules import (
    DUPLICADO_TIP_ASU,
    NO_EPS_IDE_PRC,
    PLAZO_LEGAL_EPS_DIAS,
    ExpedienteReincidenciaInput,
    analyze_suministro_reincidencia,
    classify_fallo,
    classify_materia_prop6,
    classify_reincidencia,
    compute_z_score,
    iso_week_label,
    normalize_grupo_matriz,
)


def _as_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return None


def _as_datetime(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            return val.replace(tzinfo=dt_timezone.utc)
        return val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, tzinfo=dt_timezone.utc)
    return None


def _as_bool_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    return str(val).strip().upper() in {"1", "S", "SI", "TRUE", "Y"}


def _parse_month(val: Any, fallback_date: date | None = None) -> int:
    if val is not None:
        s = str(val).strip()
        head = s.split("-", 1)[0].strip()
        if head.isdigit():
            m = int(head)
            if 1 <= m <= 12:
                return m
    if fallback_date is not None:
        return fallback_date.month
    return 1


def _days_between(start: date | None, end: date | None) -> float | None:
    if not start or not end:
        return None
    delta = (end - start).days
    if delta < 0 or delta > 3650:
        return None
    return float(delta)


# ---------------------------------------------------------------------------
# Sincronización Oracle TRASS (solo lectura)
# ---------------------------------------------------------------------------


def _mark_stale_running_runs(module: str, max_age_hours: int = 2) -> None:
    """Marca corridas huérfanas en RUNNING (> max_age_hours) como ERROR/ABORTED en PG local."""
    cutoff = timezone.now() - timedelta(hours=max_age_hours)
    TrassSyncRun.objects.filter(
        module=module, status="RUNNING", started_at__lt=cutoff
    ).update(
        status="ERROR",
        error_message="Marcada automáticamente como interrumpida (RUNNING huérfana).",
        finished_at=timezone.now(),
    )


def sync_trass_from_oracle(client: OracleReadOnlyClient, from_year: int = 2023) -> TrassSyncRun:
    _mark_stale_running_runs("trass")
    run = TrassSyncRun.objects.create(
        module="trass", status="RUNNING", params={"from_year": from_year}
    )
    fetched = 0
    upserted = 0
    try:
        # 1. Catálogos
        ubi_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_UBI):
            fetched += len(rows)
            for ide_ubi, cod_ubi, dpt, prv, dst in rows:
                ubi_objs.append(
                    TrassUbigeo(
                        ide_ubi=int(ide_ubi),
                        cod_ubi=str(cod_ubi or "").strip()[:6],
                        des_dpt=str(dpt or "").strip().upper()[:80],
                        des_prv=str(prv or "").strip().upper()[:80],
                        des_dst=str(dst or "").strip().upper()[:80],
                    )
                )
        if ubi_objs:
            TrassUbigeo.objects.bulk_create(
                ubi_objs,
                batch_size=2000,
                update_conflicts=True,
                unique_fields=["ide_ubi"],
                update_fields=["cod_ubi", "des_dpt", "des_prv", "des_dst"],
            )
            upserted += len(ubi_objs)

        eps_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_PRC, {"from_year": from_year}):
            fetched += len(rows)
            for ide_prc, doc, nom, dir_not, ind_eps, ide_ubi in rows:
                pid = int(ide_prc)
                nombre = str(nom or "").strip().upper()[:255]
                eps_objs.append(
                    TrassEps(
                        ide_prc=pid,
                        num_doc_ide=str(doc or "").strip()[:30],
                        des_nom_rzn=nombre,
                        des_dir_not=str(dir_not or "").strip()[:300],
                        ind_eps=str(ind_eps or "").strip()[:5],
                        es_no_eps=(pid == NO_EPS_IDE_PRC),
                        grupo_matriz=normalize_grupo_matriz(nombre)[:120],
                        ide_ubi=int(ide_ubi) if ide_ubi is not None else None,
                    )
                )
        if eps_objs:
            TrassEps.objects.bulk_create(
                eps_objs,
                batch_size=1000,
                update_conflicts=True,
                unique_fields=["ide_prc"],
                update_fields=[
                    "num_doc_ide",
                    "des_nom_rzn",
                    "des_dir_not",
                    "ind_eps",
                    "es_no_eps",
                    "grupo_matriz",
                    "ide_ubi",
                ],
            )
            upserted += len(eps_objs)

        tip_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_TIP_ASU):
            fetched += len(rows)
            for ide_tip, des in rows:
                tip_objs.append(
                    TrassTipoAsunto(ide_tip_asu=int(ide_tip), des_tip_asu=str(des or "").strip()[:120])
                )
        if tip_objs:
            TrassTipoAsunto.objects.bulk_create(
                tip_objs,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["ide_tip_asu"],
                update_fields=["des_tip_asu"],
            )
            upserted += len(tip_objs)

        mat_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_MAT_REC):
            fetched += len(rows)
            for ide_mat, des in rows:
                dtext = str(des or "").strip().upper()[:160]
                mat_objs.append(
                    TrassMateriaReclamo(
                        ide_mat_rec=str(ide_mat).strip()[:10],
                        des_mat_rec=dtext,
                        categoria_prop6=classify_materia_prop6(dtext),
                    )
                )
        if mat_objs:
            TrassMateriaReclamo.objects.bulk_create(
                mat_objs,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["ide_mat_rec"],
                update_fields=["des_mat_rec", "categoria_prop6"],
            )
            upserted += len(mat_objs)

        fal_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_FAL):
            fetched += len(rows)
            for ide_fal, des in rows:
                dtext = str(des or "").strip().upper()[:100]
                es_rev, es_nul, es_fun = classify_fallo(dtext)
                fal_objs.append(
                    TrassFallo(
                        ide_fal=int(ide_fal),
                        des_fal=dtext,
                        es_reversion=es_rev,
                        es_nulidad=es_nul,
                        es_fundado=es_fun,
                    )
                )
        if fal_objs:
            TrassFallo.objects.bulk_create(
                fal_objs,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["ide_fal"],
                update_fields=["des_fal", "es_reversion", "es_nulidad", "es_fundado"],
            )
            upserted += len(fal_objs)

        mot_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_MOT_FAL):
            fetched += len(rows)
            for ide_mot, ide_fal, des in rows:
                mot_objs.append(
                    TrassMotivoFallo(
                        ide_mot_fal=int(ide_mot),
                        fallo_id=int(ide_fal) if ide_fal is not None else None,
                        des_mot_fal=str(des or "").strip()[:255],
                    )
                )
        if mot_objs:
            TrassMotivoFallo.objects.bulk_create(
                mot_objs,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["ide_mot_fal"],
                update_fields=["fallo_id", "des_mot_fal"],
            )
            upserted += len(mot_objs)

        uni_objs = []
        for _cols, rows in client.query_batches(SQL_TRM_UNI):
            fetched += len(rows)
            for ide_uni, crt, des in rows:
                uni_objs.append(
                    TrassUnidad(
                        ide_uni=int(ide_uni),
                        des_uni_crt=str(crt or "").strip().upper()[:60],
                        des_uni=str(des or "").strip()[:200],
                    )
                )
        if uni_objs:
            TrassUnidad.objects.bulk_create(
                uni_objs,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["ide_uni"],
                update_fields=["des_uni_crt", "des_uni"],
            )
            upserted += len(uni_objs)

        # 2. Expedientes y suministros
        known_eps = set(TrassEps.objects.values_list("ide_prc", flat=True))
        known_ubi = set(TrassUbigeo.objects.values_list("ide_ubi", flat=True))
        known_tip = set(TrassTipoAsunto.objects.values_list("ide_tip_asu", flat=True))
        known_mat = set(TrassMateriaReclamo.objects.values_list("ide_mat_rec", flat=True))

        for _cols, rows in client.query_batches(SQL_TRM_EXPEDIENTES, {"from_year": from_year}):
            fetched += len(rows)
            sum_map: dict[int, TrassSuministro] = {}
            exp_objs: list[TrassExpediente] = []
            seen_exp: set[int] = set()
            for r in rows:
                ide_exp = int(r[0])
                if ide_exp in seen_exp:
                    continue
                seen_exp.add(ide_exp)
                fec_ing = _as_datetime(r[2])
                if fec_ing is None:
                    continue
                ide_sum = int(r[5]) if r[5] is not None else None
                cod_sum = str(r[6] or "").strip()[:200]
                dir_sum = str(r[7] or "").strip()[:300]
                ide_ubi = int(r[8]) if r[8] is not None else None
                cod_ubi = str(r[9] or "").strip()[:6]
                if ide_sum is not None:
                    sum_map[ide_sum] = TrassSuministro(
                        ide_sum=ide_sum,
                        cod_sum=cod_sum,
                        dir_sum=dir_sum,
                        ubigeo_id=ide_ubi if ide_ubi in known_ubi else None,
                        cod_ubi=cod_ubi,
                    )
                tip_id = int(r[4]) if r[4] is not None else None
                eps_id = int(r[10]) if r[10] is not None else None
                mat_id = str(r[14]).strip()[:10] if r[14] is not None else None
                semana_iso, _ = iso_week_label(fec_ing)
                exp_objs.append(
                    TrassExpediente(
                        ide_exp=ide_exp,
                        num_exp=str(r[1] or "").strip()[:40],
                        fec_ing=fec_ing,
                        ind_ent_sal=str(r[3] or "1")[:1],
                        tipo_asunto_id=tip_id if tip_id in known_tip else None,
                        es_duplicado=(tip_id == DUPLICADO_TIP_ASU),
                        suministro_id=ide_sum,
                        cod_sum=cod_sum,
                        eps_id=eps_id if eps_id in known_eps else None,
                        ide_prc_acc=int(r[11]) if r[11] is not None else None,
                        acc_num_doc=str(r[12] or "").strip()[:30],
                        acc_nombre=str(r[13] or "").strip()[:255],
                        cod_ubi=cod_ubi,
                        materia_id=mat_id if mat_id in known_mat else None,
                        fec_ini_rec_eps=_as_date(r[15]),
                        fec_res_eps=_as_date(r[16]),
                        fec_not_eps=_as_date(r[17]),
                        fec_apelacion=_as_date(r[18]),
                        fec_ini_rec=_as_date(r[19]),
                        fec_res_rec=_as_date(r[20]),
                        fec_not_rec=_as_date(r[21]),
                        anio_ing=fec_ing.year,
                        mes_ing=fec_ing.month,
                        semana_iso=semana_iso,
                    )
                )
            if sum_map:
                TrassSuministro.objects.bulk_create(
                    list(sum_map.values()),
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["ide_sum"],
                    update_fields=["cod_sum", "dir_sum", "ubigeo_id", "cod_ubi"],
                )
            if exp_objs:
                TrassExpediente.objects.bulk_create(
                    exp_objs,
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["ide_exp"],
                    update_fields=[
                        "num_exp", "fec_ing", "tipo_asunto_id", "es_duplicado",
                        "suministro_id", "cod_sum", "eps_id", "cod_ubi", "materia_id",
                        "fec_ini_rec_eps", "fec_res_eps", "fec_not_eps", "fec_apelacion",
                        "fec_ini_rec", "fec_res_rec", "fec_not_rec",
                        "anio_ing", "mes_ing", "semana_iso",
                    ],
                )
                upserted += len(exp_objs)

        # 3. Meses reclamados
        known_exp = dict(
            TrassExpediente.objects.filter(anio_ing__gte=from_year).values_list("num_exp", "ide_exp")
        )
        exp_dates = {
            r[0]: (r[1], r[2], r[3])
            for r in TrassExpediente.objects.filter(anio_ing__gte=from_year).values_list(
                "ide_exp", "fec_ini_rec_eps", "fec_res_eps", "fec_not_eps"
            )
        }
        mat_by_name = {
            m.des_mat_rec.upper(): m.ide_mat_rec for m in TrassMateriaReclamo.objects.all()
        }
        existing_exp_ids = set(exp_dates.keys())
        for _cols, rows in client.query_batches(SQL_TRM_MES_REC, {"from_year": from_year}):
            fetched += len(rows)
            mr_objs = [
                TrassMesReclamado(
                    ide_rec=int(r[0]),
                    expediente_id=int(r[1]),
                    ide_prd=str(r[2] or "").strip()[:20],
                    fec_ven_rec=_as_date(r[3]),
                    val_var_num=float(r[4]) if r[4] is not None else None,
                )
                for r in rows
                if int(r[1]) in existing_exp_ids
            ]
            if mr_objs:
                TrassMesReclamado.objects.bulk_create(
                    mr_objs, batch_size=2000, ignore_conflicts=True
                )

        # 4. Resoluciones (con motivos de fallo vía TRM_RES -> TRM_PLT -> TRM_MOT_FAL cuando exista)
        mot_join = client.detect_mot_fal_join_column()
        use_mot_fal = mot_join == ("TRM_PLT", "IDE_MOT_FAL")
        res_sql = SQL_TRM_RESOLUCIONES_WITH_MOT_FAL if use_mot_fal else SQL_TRM_RESOLUCIONES
        known_mot = set(TrassMotivoFallo.objects.values_list("ide_mot_fal", flat=True))
        for _cols, rows in client.query_batches(res_sql, {"from_year": from_year}):
            fetched += len(rows)
            res_objs = []
            seen_num: set[str] = set()
            for r in rows:
                num_exp = str(r[0] or "").strip()[:40]
                if not num_exp or num_exp in seen_num:
                    continue
                seen_num.add(num_exp)
                anio = int(r[1])
                fec_res = _as_date(r[3])
                mes = _parse_month(r[2], fec_res)
                eps_id = int(r[4]) if r[4] is not None else None
                des_mat = str(r[6] or "").strip().upper()[:160]
                des_fal = str(r[7] or "").strip().upper()[:100]
                es_rev, es_nul, es_fun = classify_fallo(des_fal)
                exp_id = known_exp.get(num_exp)
                dias_res_eps = dias_not_eps = None
                cumple = None
                if exp_id and exp_id in exp_dates:
                    f_ini, f_res, f_not = exp_dates[exp_id]
                    dias_res_eps = _days_between(f_ini, f_res)
                    dias_not_eps = _days_between(f_res, f_not)
                    if dias_res_eps is not None:
                        cumple = dias_res_eps <= PLAZO_LEGAL_EPS_DIAS
                mot_id = int(r[11]) if (use_mot_fal and len(r) > 11 and r[11] is not None) else None
                des_mot = (
                    str(r[12] or "").strip()[:255]
                    if (use_mot_fal and len(r) > 12 and r[12] is not None)
                    else ""
                )
                res_objs.append(
                    TrassResolucion(
                        num_exp=num_exp,
                        expediente_id=exp_id,
                        anio=anio,
                        mes=mes,
                        trimestre=((mes - 1) // 3) + 1,
                        fec_res=fec_res,
                        eps_id=eps_id if eps_id in known_eps else None,
                        des_nom_rzn=str(r[5] or "").strip().upper()[:255],
                        des_mat_rec=des_mat,
                        materia_id=mat_by_name.get(des_mat),
                        des_fal=des_fal,
                        es_reversion=es_rev,
                        es_nulidad=es_nul,
                        es_fundado=es_fun,
                        motivo_fallo_id=mot_id if mot_id in known_mot else None,
                        des_mot_fal=des_mot,
                        departamento=str(r[8] or "").strip().upper()[:80],
                        sala=str(r[9] or "").strip().upper()[:80],
                        dias_tramite=float(r[10]) if r[10] is not None else None,
                        dias_res_eps=dias_res_eps,
                        dias_not_eps=dias_not_eps,
                        cumple_plazo_eps=cumple,
                    )
                )
            if res_objs:
                TrassResolucion.objects.bulk_create(
                    res_objs,
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["num_exp"],
                    update_fields=[
                        "expediente_id", "anio", "mes", "trimestre", "fec_res",
                        "eps_id", "des_nom_rzn", "des_mat_rec", "materia_id",
                        "des_fal", "es_reversion", "es_nulidad", "es_fundado",
                        "motivo_fallo_id", "des_mot_fal",
                        "departamento", "sala", "dias_tramite",
                        "dias_res_eps", "dias_not_eps", "cumple_plazo_eps",
                    ],
                )
                upserted += len(res_objs)

        run.status = "OK"
        run.rows_fetched = fetched
        run.rows_upserted = upserted
        run.summary = {"mot_fal_join_detected": mot_join}
        run.finished_at = timezone.now()
        run.save()
        return run
    except Exception as exc:
        run.status = "ERROR"
        run.error_message = str(exc)
        run.finished_at = timezone.now()
        run.save()
        raise


def sync_gsf_from_oracle(client: OracleReadOnlyClient, from_year: int = 2023) -> TrassSyncRun:
    _mark_stale_running_runs("gsf")
    run = TrassSyncRun.objects.create(
        module="gsf", status="RUNNING", params={"from_year": from_year}
    )
    fetched = 0
    upserted = 0
    try:
        known_eps = set(TrassEps.objects.values_list("ide_prc", flat=True))
        known_uni = set(TrassUnidad.objects.values_list("ide_uni", flat=True))

        # Supervisiones
        for _cols, rows in client.query_batches(SQL_GSF_SUPERVISION, {"from_year": from_year}):
            fetched += len(rows)
            objs = []
            for r in rows:
                ide_eps = int(r[2]) if r[2] is not None else 0
                inf_fin = _as_date(r[6])
                inf_plazo = _as_date(r[7])
                cumple = (inf_fin <= inf_plazo) if (inf_fin and inf_plazo) else None
                objs.append(
                    GsfExpedienteSupervision(
                        source_id=str(r[0])[:80],
                        ano=int(r[1]),
                        ide_eps=ide_eps,
                        eps_id=ide_eps if ide_eps in known_eps else None,
                        es_no_eps=(ide_eps == NO_EPS_IDE_PRC),
                        fec_expediente=_as_date(r[3]),
                        fec_denuncia=_as_date(r[4]),
                        inf_sup_fec_ini=_as_date(r[5]),
                        inf_sup_fec_fin=inf_fin,
                        inf_sup_fec_plazo=inf_plazo,
                        fin_sup_fec_ini=_as_date(r[8]),
                        fin_sup_fec_fin=_as_date(r[9]),
                        fin_sup_fec_plazo=_as_date(r[10]),
                        cumple_plazo_informe=cumple,
                        estado=str(r[11] or "").strip().upper()[:80],
                    )
                )
            if objs:
                GsfExpedienteSupervision.objects.bulk_create(
                    objs,
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["source_id"],
                    update_fields=[
                        "ano", "ide_eps", "eps_id", "es_no_eps", "fec_expediente",
                        "fec_denuncia", "inf_sup_fec_ini", "inf_sup_fec_fin",
                        "inf_sup_fec_plazo", "fin_sup_fec_ini", "fin_sup_fec_fin",
                        "fin_sup_fec_plazo", "cumple_plazo_informe", "estado",
                    ],
                )
                upserted += len(objs)

        # Fiscalizaciones
        for _cols, rows in client.query_batches(SQL_GSF_FISCALIZACION, {"from_year": from_year}):
            fetched += len(rows)
            objs = []
            for r in rows:
                ide_eps = int(r[2]) if r[2] is not None else 0
                objs.append(
                    GsfExpedienteFiscalizacion(
                        source_id=str(r[0])[:80],
                        ano=int(r[1]),
                        ide_eps=ide_eps,
                        eps_id=ide_eps if ide_eps in known_eps else None,
                        es_no_eps=(ide_eps == NO_EPS_IDE_PRC),
                        fec_inicio=_as_date(r[3]),
                        fec_plazo=_as_date(r[4]),
                        fec_evaluacion=_as_date(r[5]),
                        estado=str(r[6] or "").strip().upper()[:80],
                        numero_mc_impuesto=int(r[7] or 0),
                        estado_eval_mc=str(r[8] or "").strip().upper()[:80],
                        ano_pas=int(r[9]) if r[9] is not None else None,
                        fec_venc_mas_prox=_as_date(r[10]),
                        fecha_alerta_90=_as_date(r[11]),
                    )
                )
            if objs:
                GsfExpedienteFiscalizacion.objects.bulk_create(
                    objs,
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["source_id"],
                    update_fields=[
                        "ano", "ide_eps", "eps_id", "es_no_eps", "fec_inicio",
                        "fec_plazo", "fec_evaluacion", "estado", "numero_mc_impuesto",
                        "estado_eval_mc", "ano_pas", "fec_venc_mas_prox", "fecha_alerta_90",
                    ],
                )
                upserted += len(objs)

        # Medidas Correctivas (ide_prc = unidad SUNASS; ide_eps = EPS sancionada vía GSF_EXPEDIENTE_FISCALIZACION)
        for _cols, rows in client.query_batches(SQL_GSF_MC_DETALLE, {"from_year": from_year}):
            fetched += len(rows)
            objs = []
            for r in rows:
                ide_prc = int(r[4]) if r[4] is not None else 0
                ide_eps_sanc = int(r[16]) if (len(r) > 16 and r[16] is not None) else None
                objs.append(
                    GsfMedidaCorrectiva(
                        source_id=str(r[0])[:100],
                        ano=int(r[1]),
                        numero=str(r[2] or "").strip()[:40],
                        proceso=str(r[3] or "").strip()[:80],
                        ide_prc=ide_prc,
                        eps_id=ide_prc if ide_prc in known_eps else None,
                        ide_eps=ide_eps_sanc,
                        eps_sancionada_id=(
                            ide_eps_sanc if (ide_eps_sanc is not None and ide_eps_sanc in known_eps) else None
                        ),
                        tipo_concepto=str(r[5] or "").strip()[:120],
                        codigo_concepto=str(r[6] or "").strip()[:60],
                        obs_inicial=str(r[7] or "").strip(),
                        estado=str(r[8] or "").strip().upper()[:80],
                        plazo=int(r[9]) if r[9] is not None else None,
                        tipo_dia=str(r[10] or "").strip()[:20],
                        fecha_vencimiento=_as_date(r[11]),
                        plazo_amplia=int(r[12]) if r[12] is not None else None,
                        fecha_max_emision_res=_as_date(r[13]),
                        ind_alerta=_as_bool_flag(r[14]),
                        ind_alerta_90=_as_bool_flag(r[15]),
                    )
                )
            if objs:
                GsfMedidaCorrectiva.objects.bulk_create(
                    objs,
                    batch_size=2000,
                    update_conflicts=True,
                    unique_fields=["source_id"],
                    update_fields=[
                        "ano", "numero", "proceso", "ide_prc", "eps_id",
                        "ide_eps", "eps_sancionada_id",
                        "tipo_concepto", "codigo_concepto", "obs_inicial", "estado",
                        "plazo", "tipo_dia", "fecha_vencimiento", "plazo_amplia",
                        "fecha_max_emision_res", "ind_alerta", "ind_alerta_90",
                    ],
                )
                upserted += len(objs)

        # Supervisión Positiva
        for _cols, rows in client.query_batches(SQL_SUP_POS_CAB):
            fetched += len(rows)
            ciclos = [
                SupPosCiclo(
                    ide_reg=int(r[0]),
                    ide_per=int(r[1]),
                    des_per=str(r[2] or "").strip()[:40],
                    unidad_id=int(r[3]) if r[3] is not None and int(r[3]) in known_uni else None,
                    des_uni_crt=str(r[4] or "").strip().upper()[:60],
                    fec_pro=_as_date(r[5]),
                    tot_exp=int(r[6] or 0),
                    sel_exp=int(r[7] or 0),
                )
                for r in rows
            ]
            if ciclos:
                SupPosCiclo.objects.bulk_create(
                    ciclos,
                    batch_size=500,
                    update_conflicts=True,
                    unique_fields=["ide_reg"],
                    update_fields=[
                        "ide_per", "des_per", "unidad_id", "des_uni_crt",
                        "fec_pro", "tot_exp", "sel_exp",
                    ],
                )
                upserted += len(ciclos)

        known_ciclos = set(SupPosCiclo.objects.values_list("ide_reg", flat=True))
        eps_by_name = {
            e.des_nom_rzn.upper(): e.ide_prc for e in TrassEps.objects.all()
        }
        for _cols, rows in client.query_batches(SQL_SUP_POS_DET_AGG):
            fetched += len(rows)
            det_objs = []
            for r in rows:
                ide_reg = int(r[0])
                if ide_reg not in known_ciclos:
                    continue
                des_eps = str(r[1] or "SIN EPS").strip().upper()[:200]
                det_objs.append(
                    SupPosDetalleEps(
                        ciclo_id=ide_reg,
                        des_eps=des_eps,
                        eps_id=eps_by_name.get(des_eps),
                        total_det=int(r[2] or 0),
                        procesados_det=int(r[3] or 0),
                        seleccionados_det=int(r[4] or 0),
                    )
                )
            if det_objs:
                SupPosDetalleEps.objects.bulk_create(
                    det_objs,
                    batch_size=1000,
                    update_conflicts=True,
                    unique_fields=["ciclo_id", "des_eps"],
                    update_fields=["eps_id", "total_det", "procesados_det", "seleccionados_det"],
                )
                upserted += len(det_objs)

        # Histórico POI (hasta 2025)
        for _cols, rows in client.query_batches(SQL_GSF_POI_HISTORICO, {"from_year": from_year}):
            fetched += len(rows)
            poi_objs = [
                GsfPoiActividadHistorico(
                    ano=int(r[0]),
                    mes=_parse_month(r[1]),
                    unidad_id=int(r[2]) if r[2] is not None and int(r[2]) in known_uni else None,
                    des_uni_crt=str(r[3] or "").strip().upper()[:60],
                    eps_id=int(r[4]) if r[4] is not None and int(r[4]) in known_eps else None,
                    num_ejecuta=int(r[5] or 0),
                    num_poblaciona=int(r[6] or 0),
                )
                for r in rows
            ]
            if poi_objs:
                GsfPoiActividadHistorico.objects.bulk_create(
                    poi_objs,
                    batch_size=1000,
                    update_conflicts=True,
                    unique_fields=["ano", "mes", "des_uni_crt", "eps_id"],
                    update_fields=["unidad_id", "num_ejecuta", "num_poblaciona"],
                )
                upserted += len(poi_objs)

        run.status = "OK"
        run.rows_fetched = fetched
        run.rows_upserted = upserted
        run.finished_at = timezone.now()
        run.save()
        return run
    except Exception as exc:
        run.status = "ERROR"
        run.error_message = str(exc)
        run.finished_at = timezone.now()
        run.save()
        raise


# ---------------------------------------------------------------------------
# Pre-cálculo analítico (Propuestas 1 y 2)
# ---------------------------------------------------------------------------


def precompute_trass_analytics() -> TrassSyncRun:
    """Recalcula TrassFocoSemanalDistrito y TrassReincidenciaSuministro."""
    run = TrassSyncRun.objects.create(module="precompute", status="RUNNING")
    try:
        # ---- Propuesta 1: focos semanales y Z-score 12 semanas ----
        weekly_counts: dict[tuple[str, str], dict[str, Any]] = {}
        qs_exp = TrassExpediente.objects.filter(ind_ent_sal="1").values_list(
            "cod_ubi",
            "semana_iso",
            "fec_ing",
            "cod_sum",
            "materia__des_mat_rec",
            "eps__des_nom_rzn",
        )
        for cod_ubi, semana_iso, fec_ing, cod_sum, mat_desc, eps_desc in qs_exp.iterator(chunk_size=5000):
            if not cod_ubi:
                continue
            key = (cod_ubi, semana_iso)
            st = weekly_counts.get(key)
            if st is None:
                _, monday = iso_week_label(fec_ing)
                st = {
                    "monday": monday,
                    "exp": 0,
                    "sums": set(),
                    "mats": Counter(),
                    "eps": Counter(),
                }
                weekly_counts[key] = st
            st["exp"] += 1
            if cod_sum:
                st["sums"].add(cod_sum)
            if mat_desc:
                st["mats"][mat_desc] += 1
            if eps_desc:
                st["eps"][eps_desc] += 1

        by_distrito: dict[str, list[tuple[date, str, dict[str, Any]]]] = defaultdict(list)
        for (cod_ubi, semana_iso), st in weekly_counts.items():
            by_distrito[cod_ubi].append((st["monday"], semana_iso, st))

        foco_objs: list[TrassFocoSemanalDistrito] = []
        for cod_ubi, entries in by_distrito.items():
            entries.sort(key=lambda item: item[0])
            counts_history: list[float] = []
            for monday, semana_iso, st in entries:
                hist_12 = counts_history[-12:]
                mean, std, z_score, is_alert = compute_z_score(float(st["exp"]), hist_12)
                mat_dom = st["mats"].most_common(1)[0][0] if st["mats"] else ""
                eps_pri = st["eps"].most_common(1)[0][0] if st["eps"] else ""
                foco_objs.append(
                    TrassFocoSemanalDistrito(
                        cod_ubi=cod_ubi,
                        semana_iso=semana_iso,
                        fecha_inicio_semana=monday,
                        expedientes=st["exp"],
                        suministros_unicos=len(st["sums"]),
                        media_12sem=mean,
                        std_12sem=std,
                        z_score=z_score,
                        es_alerta=is_alert,
                        materia_dominante=mat_dom[:160],
                        eps_principal=eps_pri[:255],
                    )
                )
                counts_history.append(float(st["exp"]))

        # ---- Propuesta 2: reincidencia por suministro (12m, 24m, 0=todo) ----
        res_map: dict[str, tuple[bool, date | None]] = {
            r[0]: (bool(r[1]), r[2])
            for r in TrassResolucion.objects.values_list("num_exp", "es_fundado", "fec_res")
        }
        prd_map: dict[int, set[str]] = defaultdict(set)
        for exp_id, ide_prd in TrassMesReclamado.objects.values_list("expediente_id", "ide_prd"):
            if ide_prd:
                prd_map[exp_id].add(ide_prd)

        ubi_name_map: dict[str, str] = {}
        for cod_ubi, des_dst in TrassUbigeo.objects.values_list("cod_ubi", "des_dst"):
            if cod_ubi and des_dst:
                ubi_name_map[cod_ubi] = des_dst

        sum_groups: dict[tuple[int, str], list[tuple[ExpedienteReincidenciaInput, str, str, str]]] = defaultdict(list)
        max_fec: datetime | None = None
        exp_rows = TrassExpediente.objects.filter(
            ind_ent_sal="1", eps_id__isnull=False
        ).exclude(cod_sum="").values_list(
            "ide_exp",
            "num_exp",
            "fec_ing",
            "es_duplicado",
            "eps_id",
            "cod_sum",
            "cod_ubi",
            "suministro__dir_sum",
            "materia_id",
            "materia__des_mat_rec",
        )
        for ide_exp, num_exp, fec_ing, es_dup, eps_id, cod_sum, cod_ubi, dir_sum, mat_id, mat_desc in exp_rows.iterator(chunk_size=5000):
            if max_fec is None or fec_ing > max_fec:
                max_fec = fec_ing
            es_fun, fec_res = res_map.get(num_exp, (False, None))
            inp = ExpedienteReincidenciaInput(
                ide_exp=ide_exp,
                fec_ing=fec_ing,
                materia_key=mat_id or "",
                es_duplicado=bool(es_dup),
                es_fundado_resuelto=es_fun,
                fec_res=fec_res,
                periodos_prd=frozenset(prd_map.get(ide_exp, ())),
            )
            sum_groups[(int(eps_id), cod_sum)].append(
                (inp, cod_ubi or "", dir_sum or "", mat_desc or "")
            )

        ref_dt = max_fec or timezone.now()
        reinc_objs: list[TrassReincidenciaSuministro] = []
        for ventana in (12, 24, 0):
            cutoff = ref_dt - timedelta(days=30 * ventana) if ventana > 0 else None
            for (eps_id, cod_sum), items in sum_groups.items():
                filtered = [it for it in items if cutoff is None or it[0].fec_ing >= cutoff]
                nivel = classify_reincidencia(len(filtered), ventana)
                if nivel is None:
                    continue
                metrics = analyze_suministro_reincidencia([it[0] for it in filtered])
                mats = Counter(it[3] for it in filtered if it[3])
                last_item = max(filtered, key=lambda it: it[0].fec_ing)
                cod_ubi = last_item[1]
                reinc_objs.append(
                    TrassReincidenciaSuministro(
                        ventana_meses=ventana,
                        eps_id=eps_id,
                        cod_sum=cod_sum,
                        dir_sum=last_item[2][:300],
                        cod_ubi=cod_ubi[:6],
                        distrito=ubi_name_map.get(cod_ubi, "")[:80],
                        n_expedientes=metrics["n_expedientes"],
                        nivel_reincidencia=nivel,
                        reincidencia_post_fundado=metrics["reincidencia_post_fundado"],
                        n_fundados_previos=metrics["n_fundados_previos"],
                        tiene_duplicados=metrics["tiene_duplicados"],
                        posible_acumulable=metrics["posible_acumulable"],
                        dias_promedio_entre_reclamos=metrics["dias_promedio_entre_reclamos"],
                        materia_predominante=(mats.most_common(1)[0][0] if mats else "")[:160],
                        ultimo_ingreso=last_item[0].fec_ing,
                    )
                )

        with transaction.atomic():
            TrassFocoSemanalDistrito.objects.all().delete()
            if foco_objs:
                TrassFocoSemanalDistrito.objects.bulk_create(foco_objs, batch_size=2000)
            TrassReincidenciaSuministro.objects.all().delete()
            if reinc_objs:
                TrassReincidenciaSuministro.objects.bulk_create(reinc_objs, batch_size=2000)

        run.status = "OK"
        run.rows_upserted = len(foco_objs) + len(reinc_objs)
        run.summary = {
            "focos_semanales": len(foco_objs),
            "reincidencias": len(reinc_objs),
            "alertas_z2": sum(1 for f in foco_objs if f.es_alerta),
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


# ---------------------------------------------------------------------------
# Seed demo determinístico (no sobreescribe MEF real por defecto)
# ---------------------------------------------------------------------------


def seed_demo_data(*, include_mef: bool = False, clear: bool = False) -> TrassSyncRun:
    """Genera datos sintéticos realistas para probar las 6 propuestas sin Oracle."""
    rng = random.Random(20261230)
    run = TrassSyncRun.objects.create(
        module="demo", status="RUNNING", params={"include_mef": include_mef, "clear": clear}
    )
    try:
        with transaction.atomic():
            if clear:
                TrassReincidenciaSuministro.objects.all().delete()
                TrassFocoSemanalDistrito.objects.all().delete()
                TrassMesReclamado.objects.all().delete()
                TrassResolucion.objects.all().delete()
                TrassExpediente.objects.all().delete()
                TrassSuministro.objects.all().delete()
                GsfMedidaCorrectiva.objects.all().delete()
                GsfExpedienteFiscalizacion.objects.all().delete()
                GsfExpedienteSupervision.objects.all().delete()
                SupPosDetalleEps.objects.all().delete()
                SupPosCiclo.objects.all().delete()
                GsfPoiActividadHistorico.objects.all().delete()

            # 1. Ubigeos representativos (coinciden con distritos reales del Perú)
            ubigeos_seed = [
                (1, "150132", "LIMA", "LIMA", "SAN JUAN DE LURIGANCHO"),
                (2, "150110", "LIMA", "LIMA", "COMAS"),
                (3, "070101", "CALLAO", "CALLAO", "CALLAO"),
                (4, "110101", "ICA", "ICA", "ICA"),
                (5, "200101", "PIURA", "PIURA", "PIURA"),
                (6, "130101", "LA LIBERTAD", "TRUJILLO", "TRUJILLO"),
                (7, "230101", "TACNA", "TACNA", "TACNA"),
                (8, "160101", "LORETO", "MAYNAS", "IQUITOS"),
                (9, "040101", "AREQUIPA", "AREQUIPA", "AREQUIPA"),
                (10, "080101", "CUSCO", "CUSCO", "CUSCO"),
                (11, "140101", "LAMBAYEQUE", "CHICLAYO", "CHICLAYO"),
                (12, "021801", "ANCASH", "SANTA", "CHIMBOTE"),
            ]
            TrassUbigeo.objects.bulk_create(
                [
                    TrassUbigeo(ide_ubi=i, cod_ubi=c, des_dpt=d, des_prv=p, des_dst=t)
                    for i, c, d, p, t in ubigeos_seed
                ],
                update_conflicts=True,
                unique_fields=["ide_ubi"],
                update_fields=["cod_ubi", "des_dpt", "des_prv", "des_dst"],
            )
            ubi_coords = {
                "150132": (-77.001, -11.986),
                "150110": (-77.049, -11.946),
                "070101": (-77.125, -12.056),
                "110101": (-75.729, -14.068),
                "200101": (-80.632, -5.194),
                "130101": (-79.028, -8.111),
                "230101": (-70.253, -18.006),
                "160101": (-73.251, -3.749),
                "040101": (-71.537, -16.409),
                "080101": (-71.967, -13.532),
                "140101": (-79.840, -6.771),
                "021801": (-78.578, -9.085),
            }

            # 2. EPS (incluye EMAPICA punto ciego, GRAU, SEDAPAL Equipos Comerciales y No EPS)
            eps_seed = [
                (1001, "20104766402", "EPS EMAPICA S.A.", "1", False, 4),
                (1002, "20102762925", "EPS GRAU S.A.", "1", False, 5),
                (1003, "20100152356", "EQUIPO COMERCIAL SJL", "1", False, 1),
                (1004, "20100152356", "EQUIPO COMERCIAL COMAS", "1", False, 2),
                (1005, "20100152356", "EQUIPO COMERCIAL CALLAO", "1", False, 3),
                (1006, "20131911310", "SEDALIB S.A.", "1", False, 6),
                (1007, "20103845328", "SEDALORETO S.A.", "1", False, 8),
                (1008, "20100211034", "SEDAPAR S.A.", "1", False, 9),
                (1009, "20116225779", "EPSEL S.A.", "1", False, 11),
                (1010, "20147626712", "EPS TACNA S.A.", "1", False, 7),
                (1011, "20136209427", "SEDACUSCO S.A.", "1", False, 10),
                (1012, "20114697028", "SEDACHIMBOTE S.A.", "1", False, 12),
                (NO_EPS_IDE_PRC, "00000000000", "PRESTADORES NO EPS", "0", True, None),
            ]
            TrassEps.objects.bulk_create(
                [
                    TrassEps(
                        ide_prc=i,
                        num_doc_ide=ruc,
                        des_nom_rzn=nom,
                        ind_eps=ind,
                        es_no_eps=is_no,
                        grupo_matriz=normalize_grupo_matriz(nom),
                        ide_ubi=ubi,
                    )
                    for i, ruc, nom, ind, is_no, ubi in eps_seed
                ],
                update_conflicts=True,
                unique_fields=["ide_prc"],
                update_fields=["num_doc_ide", "des_nom_rzn", "ind_eps", "es_no_eps", "grupo_matriz", "ide_ubi"],
            )

            # 3. Catálogos
            tip_seed = [
                (1, "APELACION"),
                (2, "QUEJA"),
                (3, "DENUNCIA"),
                (4, "SILENCIO ADMINISTRATIVO"),
                (5, "RECONSIDERACION"),
                (DUPLICADO_TIP_ASU, "DUPLICADO"),
            ]
            TrassTipoAsunto.objects.bulk_create(
                [TrassTipoAsunto(ide_tip_asu=i, des_tip_asu=d) for i, d in tip_seed],
                update_conflicts=True,
                unique_fields=["ide_tip_asu"],
                update_fields=["des_tip_asu"],
            )

            mat_seed = [
                ("01", "CONSUMO MEDIDO"),
                ("02", "FACTURACION"),
                ("03", "FALTA DE AGUA"),
                ("04", "BAJA PRESION"),
                ("05", "CALIDAD DEL SERVICIO"),
                ("06", "ALCANTARILLADO Y DESAGUE"),
                ("07", "CORTE INDEBIDO"),
                ("08", "LECTURA DE MEDIDOR"),
            ]
            TrassMateriaReclamo.objects.bulk_create(
                [
                    TrassMateriaReclamo(
                        ide_mat_rec=i, des_mat_rec=d, categoria_prop6=classify_materia_prop6(d)
                    )
                    for i, d in mat_seed
                ],
                update_conflicts=True,
                unique_fields=["ide_mat_rec"],
                update_fields=["des_mat_rec", "categoria_prop6"],
            )

            fal_seed = [
                (1, "FUNDADO"),
                (2, "FUNDADO EN PARTE"),
                (3, "INFUNDADO"),
                (4, "NULO"),
                (5, "IMPROCEDENTE"),
            ]
            TrassFallo.objects.bulk_create(
                [
                    TrassFallo(
                        ide_fal=i,
                        des_fal=d,
                        es_reversion=classify_fallo(d)[0],
                        es_nulidad=classify_fallo(d)[1],
                        es_fundado=classify_fallo(d)[2],
                    )
                    for i, d in fal_seed
                ],
                update_conflicts=True,
                unique_fields=["ide_fal"],
                update_fields=["des_fal", "es_reversion", "es_nulidad", "es_fundado"],
            )

            mot_seed = [
                (1, 4, "FALTA DE NOTIFICACION VALIDA"),
                (2, 4, "INDEBIDA MOTIVACION DE RESOLUCION EPS"),
                (3, 4, "OMISION DE INSPECCION INTERNA"),
                (4, 1, "ERROR DE LECTURA DE MEDIDOR"),
                (5, 1, "CONSUMO ATIPICO NO VERIFICADO"),
                (6, 2, "REFACTURACION PARCIAL POR FUGA"),
            ]
            TrassMotivoFallo.objects.bulk_create(
                [TrassMotivoFallo(ide_mot_fal=i, fallo_id=f, des_mot_fal=d) for i, f, d in mot_seed],
                update_conflicts=True,
                unique_fields=["ide_mot_fal"],
                update_fields=["fallo_id", "des_mot_fal"],
            )

            uni_seed = [
                (1, "TRASS", "Tribunal Administrativo de Solución de Reclamos"),
                (2, "GRT", "Gerencia de Regulación Tarifaria"),
                (3, "DAP", "Dirección de Ámbito de la Prestación"),
                (4, "DF", "Dirección de Fiscalización"),
            ]
            TrassUnidad.objects.bulk_create(
                [TrassUnidad(ide_uni=i, des_uni_crt=c, des_uni=d) for i, c, d in uni_seed],
                update_conflicts=True,
                unique_fields=["ide_uni"],
                update_fields=["des_uni_crt", "des_uni"],
            )

            # 4. Suministros, Expedientes, Meses y Resoluciones (2024-2026)
            # Reversion target rates mirror empirical findings (EMAPICA ~92%, GRAU ~64%)
            eps_profiles = {
                1001: ("110101", "ICA", 180, 0.92, 0.22),
                1002: ("200101", "PIURA", 170, 0.64, 0.14),
                1003: ("150132", "LIMA", 140, 0.52, 0.10),
                1004: ("150110", "LIMA", 110, 0.48, 0.09),
                1005: ("070101", "CALLAO", 95, 0.50, 0.11),
                1006: ("130101", "LA LIBERTAD", 120, 0.78, 0.20),
                1007: ("160101", "LORETO", 90, 0.75, 0.18),
                1008: ("040101", "AREQUIPA", 100, 0.42, 0.08),
                1009: ("140101", "LAMBAYEQUE", 105, 0.60, 0.13),
                1010: ("230101", "TACNA", 95, 0.58, 0.12),
                1011: ("080101", "CUSCO", 80, 0.45, 0.09),
                1012: ("021801", "ANCASH", 85, 0.55, 0.11),
            }
            ubi_id_by_code = {c: i for i, c, _, _, _ in ubigeos_seed}
            eps_name_by_id = {i: nom for i, _, nom, _, _, _ in eps_seed}
            salas = ["SALA 1", "SALA 2", "SALA COLEGIADA"]
            start_day = date(2024, 1, 5)
            end_day = date(2026, 12, 20)
            total_days = (end_day - start_day).days

            sum_objs: list[TrassSuministro] = []
            exp_objs: list[TrassExpediente] = []
            mr_objs: list[TrassMesReclamado] = []
            res_objs: list[TrassResolucion] = []
            next_sum_id = 1
            next_exp_id = 1

            for eps_id, (cod_ubi, dept, count, rev_rate, nul_rate) in eps_profiles.items():
                lon_base, lat_base = ubi_coords[cod_ubi]
                # Create some chronic suministros per EPS
                chronic_codes = [f"SUM-{eps_id}-CHR-{k:02d}" for k in range(1, 5)]
                for k, ccode in enumerate(chronic_codes):
                    s_id = next_sum_id
                    next_sum_id += 1
                    sum_objs.append(
                        TrassSuministro(
                            ide_sum=s_id,
                            cod_sum=ccode,
                            dir_sum=f"AV. PRINCIPAL {100 + k * 25}, {dept}",
                            ubigeo_id=ubi_id_by_code[cod_ubi],
                            cod_ubi=cod_ubi,
                            geom=f"SRID=4326;POINT({lon_base + rng.uniform(-0.02, 0.02):.6f} {lat_base + rng.uniform(-0.02, 0.02):.6f})",
                            geocode_status="ok",
                            geocode_source="demo",
                        )
                    )
                    # 4 filings per chronic suministro including duplicate and post-fundado
                    mat_id = "01" if k % 2 == 0 else "03"
                    base_d = date(2026, 1, 10) + timedelta(days=k * 15)
                    for step in range(4):
                        e_id = next_exp_id
                        next_exp_id += 1
                        f_ing = datetime.combine(
                            base_d + timedelta(days=step * 25), datetime.min.time(), tzinfo=dt_timezone.utc
                        )
                        tip = DUPLICADO_TIP_ASU if step == 2 else 1
                        num_exp = f"{f_ing.year}-{e_id:06d}"
                        sem_iso, _ = iso_week_label(f_ing)
                        f_ini_eps = f_ing.date() - timedelta(days=45)
                        d_eps = rng.randint(15, 42)
                        f_res_eps = f_ini_eps + timedelta(days=d_eps)
                        f_not_eps = f_res_eps + timedelta(days=rng.randint(2, 10))
                        exp_objs.append(
                            TrassExpediente(
                                ide_exp=e_id,
                                num_exp=num_exp,
                                fec_ing=f_ing,
                                ind_ent_sal="1",
                                tipo_asunto_id=tip,
                                es_duplicado=(tip == DUPLICADO_TIP_ASU),
                                suministro_id=s_id,
                                cod_sum=ccode,
                                eps_id=eps_id,
                                cod_ubi=cod_ubi,
                                materia_id=mat_id,
                                fec_ini_rec_eps=f_ini_eps,
                                fec_res_eps=f_res_eps,
                                fec_not_eps=f_not_eps,
                                fec_apelacion=f_ing.date(),
                                anio_ing=f_ing.year,
                                mes_ing=f_ing.month,
                                semana_iso=sem_iso,
                            )
                        )
                        mr_objs.append(
                            TrassMesReclamado(
                                ide_rec=e_id,
                                expediente_id=e_id,
                                ide_prd=f"{f_ing.year}{max(1, f_ing.month - 1):02d}",
                                fec_ven_rec=f_ing.date() - timedelta(days=20),
                                val_var_num=round(rng.uniform(45.0, 290.0), 2),
                            )
                        )
                        if step == 0:
                            f_res = f_ing.date() + timedelta(days=20)
                            res_objs.append(
                                TrassResolucion(
                                    num_exp=num_exp,
                                    expediente_id=e_id,
                                    anio=f_res.year,
                                    mes=f_res.month,
                                    trimestre=((f_res.month - 1) // 3) + 1,
                                    fec_res=f_res,
                                    eps_id=eps_id,
                                    des_nom_rzn=eps_name_by_id[eps_id],
                                    des_mat_rec=dict(mat_seed)[mat_id],
                                    materia_id=mat_id,
                                    des_fal="FUNDADO",
                                    es_reversion=True,
                                    es_nulidad=False,
                                    es_fundado=True,
                                    motivo_fallo_id=4,
                                    des_mot_fal="ERROR DE LECTURA DE MEDIDOR",
                                    departamento=dept,
                                    sala=salas[e_id % 3],
                                    dias_tramite=20.0,
                                    dias_res_eps=float(d_eps),
                                    dias_not_eps=float((f_not_eps - f_res_eps).days),
                                    cumple_plazo_eps=(d_eps <= PLAZO_LEGAL_EPS_DIAS),
                                )
                            )

                # Regular expedientes + recent spike for ICA, TRUJILLO, TACNA, SJL
                spike_district = cod_ubi in {"110101", "130101", "230101", "150132"}
                for j in range(count):
                    s_id = next_sum_id
                    next_sum_id += 1
                    ccode = f"SUM-{eps_id}-{j:04d}"
                    has_geom = rng.random() < 0.85
                    geom = (
                        f"SRID=4326;POINT({lon_base + rng.uniform(-0.04, 0.04):.6f} {lat_base + rng.uniform(-0.04, 0.04):.6f})"
                        if has_geom
                        else None
                    )
                    sum_objs.append(
                        TrassSuministro(
                            ide_sum=s_id,
                            cod_sum=ccode,
                            dir_sum=f"JR. LOS AGUAJALES {200 + j}, {dept}",
                            ubigeo_id=ubi_id_by_code[cod_ubi],
                            cod_ubi=cod_ubi,
                            geom=geom,
                            geocode_status="ok" if has_geom else "pending",
                            geocode_source="demo" if has_geom else "",
                        )
                    )
                    if spike_district and j >= int(count * 0.82):
                        d_ing = date(2026, 12, 14) + timedelta(days=rng.randint(0, 6))
                    else:
                        d_ing = start_day + timedelta(days=rng.randint(0, total_days))
                    e_id = next_exp_id
                    next_exp_id += 1
                    f_ing = datetime.combine(d_ing, datetime.min.time(), tzinfo=dt_timezone.utc)
                    sem_iso, _ = iso_week_label(f_ing)
                    mat_id, mat_name = rng.choice(mat_seed)
                    tip = 2 if rng.random() < 0.22 else (DUPLICADO_TIP_ASU if rng.random() < 0.03 else 1)
                    num_exp = f"{d_ing.year}-{e_id:06d}"
                    f_ini_eps = d_ing - timedelta(days=rng.randint(35, 70))
                    d_eps = rng.randint(12, 48)
                    f_res_eps = f_ini_eps + timedelta(days=d_eps)
                    f_not_eps = f_res_eps + timedelta(days=rng.randint(1, 12))
                    exp_objs.append(
                        TrassExpediente(
                            ide_exp=e_id,
                            num_exp=num_exp,
                            fec_ing=f_ing,
                            ind_ent_sal="1",
                            tipo_asunto_id=tip,
                            es_duplicado=(tip == DUPLICADO_TIP_ASU),
                            suministro_id=s_id,
                            cod_sum=ccode,
                            eps_id=eps_id,
                            cod_ubi=cod_ubi,
                            materia_id=mat_id,
                            fec_ini_rec_eps=f_ini_eps,
                            fec_res_eps=f_res_eps,
                            fec_not_eps=f_not_eps,
                            fec_apelacion=d_ing,
                            anio_ing=d_ing.year,
                            mes_ing=d_ing.month,
                            semana_iso=sem_iso,
                        )
                    )
                    if rng.random() < 0.90:
                        f_res = min(end_day, d_ing + timedelta(days=rng.randint(15, 65)))
                        u = rng.random()
                        if u < nul_rate:
                            fal_name, mot_id, mot_desc = "NULO", rng.choice([1, 2, 3]), dict((m[0], m[2]) for m in mot_seed)[1]
                            if mot_id == 2:
                                mot_desc = "INDEBIDA MOTIVACION DE RESOLUCION EPS"
                            elif mot_id == 3:
                                mot_desc = "OMISION DE INSPECCION INTERNA"
                        elif u < rev_rate:
                            if rng.random() < 0.7:
                                fal_name, mot_id, mot_desc = "FUNDADO", 4, "ERROR DE LECTURA DE MEDIDOR"
                            else:
                                fal_name, mot_id, mot_desc = "FUNDADO EN PARTE", 6, "REFACTURACION PARCIAL POR FUGA"
                        elif u < rev_rate + 0.08:
                            fal_name, mot_id, mot_desc = "IMPROCEDENTE", None, ""
                        else:
                            fal_name, mot_id, mot_desc = "INFUNDADO", None, ""
                        es_rev, es_nul, es_fun = classify_fallo(fal_name)
                        res_objs.append(
                            TrassResolucion(
                                num_exp=num_exp,
                                expediente_id=e_id,
                                anio=f_res.year,
                                mes=f_res.month,
                                trimestre=((f_res.month - 1) // 3) + 1,
                                fec_res=f_res,
                                eps_id=eps_id,
                                des_nom_rzn=eps_name_by_id[eps_id],
                                des_mat_rec=mat_name,
                                materia_id=mat_id,
                                des_fal=fal_name,
                                es_reversion=es_rev,
                                es_nulidad=es_nul,
                                es_fundado=es_fun,
                                motivo_fallo_id=mot_id,
                                des_mot_fal=mot_desc,
                                departamento=dept,
                                sala=salas[e_id % 3],
                                dias_tramite=float((f_res - d_ing).days),
                                dias_res_eps=float(d_eps),
                                dias_not_eps=float((f_not_eps - f_res_eps).days),
                                cumple_plazo_eps=(d_eps <= PLAZO_LEGAL_EPS_DIAS),
                            )
                        )

            TrassSuministro.objects.bulk_create(sum_objs, batch_size=2000, ignore_conflicts=True)
            TrassExpediente.objects.bulk_create(exp_objs, batch_size=2000, ignore_conflicts=True)
            TrassMesReclamado.objects.bulk_create(mr_objs, batch_size=2000, ignore_conflicts=True)
            TrassResolucion.objects.bulk_create(res_objs, batch_size=2000, ignore_conflicts=True)

            # 5. GSF Supervisiones / Fiscalizaciones / MC (EMAPICA baja GSF, GRAU alta GSF)
            gsf_counts = {
                1001: (14, 6, 2),   # EMAPICA: punto ciego!
                1002: (52, 34, 18), # GRAU: alta supervisión
                1003: (24, 12, 8),
                1004: (18, 9, 5),
                1005: (16, 8, 4),
                1006: (12, 5, 3),   # SEDALIB: punto ciego
                1007: (10, 4, 2),   # SEDALORETO: punto ciego
                1008: (35, 18, 9),
                1009: (28, 14, 7),
                1010: (22, 10, 5),
                1011: (25, 11, 6),
                1012: (20, 9, 4),
                NO_EPS_IDE_PRC: (80, 10, 0),
            }
            sup_objs = []
            fis_objs = []
            mc_objs = []
            for eps_id, (n_sup, n_fis, n_mc) in gsf_counts.items():
                is_no = eps_id == NO_EPS_IDE_PRC
                for idx in range(n_sup):
                    yr = 2025 if idx % 2 == 0 else 2026
                    f_exp = date(yr, rng.randint(1, 12), rng.randint(1, 25))
                    f_plazo = f_exp + timedelta(days=30)
                    f_fin = f_exp + timedelta(days=rng.randint(15, 42))
                    sup_objs.append(
                        GsfExpedienteSupervision(
                            source_id=f"DEMO-SUP-{eps_id}-{idx}",
                            ano=yr,
                            ide_eps=eps_id,
                            eps_id=eps_id,
                            es_no_eps=is_no,
                            fec_expediente=f_exp,
                            inf_sup_fec_ini=f_exp,
                            inf_sup_fec_fin=f_fin,
                            inf_sup_fec_plazo=f_plazo,
                            cumple_plazo_informe=(f_fin <= f_plazo),
                            estado=rng.choice(["CONCLUIDO", "EN PROCESO", "EVALUACION"]),
                        )
                    )
                for idx in range(n_fis):
                    yr = 2025 if idx % 2 == 0 else 2026
                    f_ini = date(yr, rng.randint(1, 12), rng.randint(1, 25))
                    fis_objs.append(
                        GsfExpedienteFiscalizacion(
                            source_id=f"DEMO-FIS-{eps_id}-{idx}",
                            ano=yr,
                            ide_eps=eps_id,
                            eps_id=eps_id,
                            es_no_eps=is_no,
                            fec_inicio=f_ini,
                            fec_plazo=f_ini + timedelta(days=45),
                            estado=rng.choice(["CONCLUIDO", "EN EVALUACION", "EN PAS"]),
                            numero_mc_impuesto=1 if idx < n_mc else 0,
                            estado_eval_mc=rng.choice(["PENDIENTE", "EVALUADA", "INFORME EMITIDO"]),
                            ano_pas=yr if idx % 4 == 0 else None,
                            fec_venc_mas_prox=f_ini + timedelta(days=60),
                            fecha_alerta_90=f_ini + timedelta(days=90),
                        )
                    )
                conceptos = ["CALIDAD DEL AGUA", "CONTINUIDAD", "CLORACION", "FACTURACION", "MANTENIMIENTO REDES"]
                estados_mc = [
                    "EN PROCESO", "EN PROCESO", "EN PROCESO", "IMPLEMENTADA TOTAL",
                    "IMPLEMENTADA PARCIAL", "INCUMPLIDA", "ARCHIVADA",
                ]
                for idx in range(n_mc):
                    yr = 2025 if idx % 2 == 0 else 2026
                    estado = estados_mc[idx % len(estados_mc)]
                    venc = date(yr, rng.randint(1, 11), rng.randint(1, 25))
                    if estado == "EN PROCESO" and idx % 3 == 0:
                        venc = date(2027, 2, 15)  # en plazo
                    mc_objs.append(
                        GsfMedidaCorrectiva(
                            source_id=f"DEMO-MC-{eps_id}-{idx}",
                            ano=yr,
                            numero=f"MC-{yr}-{eps_id}-{idx:03d}",
                            proceso=f"PROC-{yr}-{idx:03d}",
                            ide_prc=eps_id,
                            eps_id=eps_id,
                            ide_eps=eps_id,
                            eps_sancionada_id=eps_id,
                            tipo_concepto=conceptos[idx % len(conceptos)],
                            codigo_concepto=f"C{(idx % 5) + 1:02d}",
                            obs_inicial=conceptos[idx % len(conceptos)],
                            estado=estado,
                            plazo=60,
                            tipo_dia="HABILES",
                            fecha_vencimiento=venc,
                            plazo_amplia=15 if idx % 4 == 0 else 0,
                            fecha_max_emision_res=venc + timedelta(days=90),
                            ind_alerta=(estado == "EN PROCESO" and venc < date(2026, 12, 30)),
                            ind_alerta_90=(estado in {"EN PROCESO", "IMPLEMENTADA PARCIAL"} and idx % 2 == 0),
                        )
                    )
            GsfExpedienteSupervision.objects.bulk_create(sup_objs, batch_size=1000, ignore_conflicts=True)
            GsfExpedienteFiscalizacion.objects.bulk_create(fis_objs, batch_size=1000, ignore_conflicts=True)
            GsfMedidaCorrectiva.objects.bulk_create(mc_objs, batch_size=1000, ignore_conflicts=True)

            # 6. Supervisión Positiva + POI histórico (hasta 2025)
            ciclos_seed = [
                (1, 1, "2025-I", 1, "TRASS", date(2025, 6, 30), 24500, 95),
                (2, 1, "2025-I", 2, "GRT", date(2025, 6, 30), 1200, 40),
                (3, 2, "2025-II", 1, "TRASS", date(2025, 12, 20), 27100, 102),
                (4, 2, "2025-II", 3, "DAP", date(2025, 12, 20), 850, 35),
                (5, 3, "2026-I", 1, "TRASS", date(2026, 7, 9), 29802, 105),
                (6, 3, "2026-I", 2, "GRT", date(2026, 7, 9), 1410, 44),
            ]
            SupPosCiclo.objects.bulk_create(
                [
                    SupPosCiclo(
                        ide_reg=r, ide_per=ip, des_per=dp, unidad_id=u, des_uni_crt=uc,
                        fec_pro=fp, tot_exp=te, sel_exp=se,
                    )
                    for r, ip, dp, u, uc, fp, te, se in ciclos_seed
                ],
                update_conflicts=True,
                unique_fields=["ide_reg"],
                update_fields=["ide_per", "des_per", "unidad_id", "des_uni_crt", "fec_pro", "tot_exp", "sel_exp"],
            )
            det_objs = []
            for ide_reg, _, _, _, _, _, _, sel_exp in ciclos_seed:
                for eps_id in (1001, 1002, 1003, 1006, 1008):
                    det_objs.append(
                        SupPosDetalleEps(
                            ciclo_id=ide_reg,
                            des_eps=eps_name_by_id[eps_id],
                            eps_id=eps_id,
                            total_det=max(5, sel_exp // 5),
                            seleccionados_det=max(3, sel_exp // 6),
                            procesados_det=max(2, sel_exp // 7),
                        )
                    )
            SupPosDetalleEps.objects.bulk_create(det_objs, ignore_conflicts=True)

            poi_objs = []
            for yr in (2024, 2025):
                for mes in range(1, 13):
                    for eps_id in (1001, 1002, 1003, 1006, 1008, 1010):
                        poi_objs.append(
                            GsfPoiActividadHistorico(
                                ano=yr,
                                mes=mes,
                                unidad_id=4,
                                des_uni_crt="DF",
                                eps_id=eps_id,
                                num_ejecuta=rng.randint(2, 15),
                                num_poblaciona=rng.randint(5000, 120000),
                            )
                        )
            GsfPoiActividadHistorico.objects.bulk_create(poi_objs, ignore_conflicts=True)

            # 7. MEF demo ONLY when explicitly requested AND table is empty
            if include_mef and not MefSaneamientoDistritalAnual.objects.exists():
                m_rows = []
                a_rows = []
                for yr in (2024, 2025, 2026):
                    for _, cod_ubi, dept, prv, dst in ubigeos_seed:
                        pim = Decimal(rng.randint(2_000_000, 45_000_000))
                        dev = (pim * Decimal(str(round(rng.uniform(0.35, 0.92), 2)))).quantize(Decimal("0.01"))
                        m_rows.append(
                            MefSaneamientoMensual(
                                ano_eje=yr, mes_eje=0, cod_ubi=cod_ubi,
                                departamento_meta=cod_ubi[:2], departamento_meta_nombre=dept,
                                departamento_ejecutora_nombre=dept, provincia_ejecutora_nombre=prv,
                                distrito_ejecutora_nombre=dst, nivel_gobierno="M", tipo_act_proy="2",
                                pia=pim, pim=pim, certificado=pim, devengado=Decimal("0"), girado=Decimal("0"),
                                num_proyectos=rng.randint(2, 12), archivo_fuente="demo",
                            )
                        )
                        a_rows.append(
                            MefSaneamientoDistritalAnual(
                                ano_eje=yr, cod_ubi=cod_ubi,
                                departamento_meta=cod_ubi[:2], departamento_meta_nombre=dept,
                                departamento_ejecutora_nombre=dept, provincia_ejecutora_nombre=prv,
                                distrito_ejecutora_nombre=dst, nivel_gobierno="M", tipo_act_proy="2",
                                pia=pim, pim=pim, certificado=pim, devengado=dev, girado=dev,
                                ultimo_mes_cargado=10 if yr == 2026 else 12, num_proyectos=rng.randint(2, 12),
                            )
                        )
                MefSaneamientoMensual.objects.bulk_create(m_rows, ignore_conflicts=True)
                MefSaneamientoDistritalAnual.objects.bulk_create(a_rows, ignore_conflicts=True)

        run.status = "OK"
        run.rows_upserted = len(exp_objs) + len(res_objs) + len(sup_objs) + len(fis_objs) + len(mc_objs)
        run.summary = {
            "suministros": len(sum_objs),
            "expedientes": len(exp_objs),
            "resoluciones": len(res_objs),
            "supervisiones": len(sup_objs),
            "fiscalizaciones": len(fis_objs),
            "medidas_correctivas": len(mc_objs),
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
