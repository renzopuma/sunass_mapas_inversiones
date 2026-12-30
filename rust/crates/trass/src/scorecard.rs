use crate::common::{
    compute_scorecard_compuesto, db_err, json_error, json_response, opt_str, parse_bool_default,
    parse_opt_date, parse_opt_i32, parse_pagination, pct, round2, API_VERSION, AppState,
};
use axum::{
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::NaiveDate;
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

struct ScorecardFilter {
    desde: Option<NaiveDate>,
    hasta: Option<NaiveDate>,
    anio: Option<i32>,
    trimestre: Option<i32>,
    eps_ids: Vec<i64>,
    departamento: Option<String>,
    materia: Option<String>,
    sala: Option<String>,
    min_n: i64,
    consolidar_sedapal: bool,
}

impl ScorecardFilter {
    fn from_params(p: &HashMap<String, String>) -> Result<Self, String> {
        let eps_ids: Vec<i64> = opt_str(p, "eps_ids")
            .map(|s| {
                s.split(',')
                    .filter_map(|x| x.trim().parse::<i64>().ok())
                    .collect()
            })
            .unwrap_or_default();
        Ok(Self {
            desde: parse_opt_date(opt_str(p, "desde"), "desde")?,
            hasta: parse_opt_date(opt_str(p, "hasta"), "hasta")?,
            anio: parse_opt_i32(opt_str(p, "anio"), "anio")?,
            trimestre: parse_opt_i32(opt_str(p, "trimestre"), "trimestre")?,
            eps_ids,
            departamento: opt_str(p, "departamento").map(|s| s.to_uppercase()),
            materia: opt_str(p, "materia").map(|s| s.to_uppercase()),
            sala: opt_str(p, "sala").map(|s| s.to_uppercase()),
            min_n: parse_opt_i32(opt_str(p, "min_n"), "min_n")?.unwrap_or(30).max(1) as i64,
            consolidar_sedapal: parse_bool_default(opt_str(p, "consolidar_sedapal"), false),
        })
    }

    fn push_where(&self, qb: &mut QueryBuilder<'_, Postgres>) {
        qb.push(" 1=1 ");
        if let Some(d) = self.desde {
            qb.push(" AND r.fec_res >= ").push_bind(d);
        }
        if let Some(h) = self.hasta {
            qb.push(" AND r.fec_res <= ").push_bind(h);
        }
        if let Some(a) = self.anio {
            qb.push(" AND r.anio = ").push_bind(a as i16);
        }
        if let Some(t) = self.trimestre {
            qb.push(" AND r.trimestre = ").push_bind(t as i16);
        }
        if !self.eps_ids.is_empty() {
            qb.push(" AND r.eps_id = ANY(")
                .push_bind(self.eps_ids.clone())
                .push(")");
        }
        if let Some(ref dpt) = self.departamento {
            qb.push(" AND UPPER(r.departamento) = ").push_bind(dpt.clone());
        }
        if let Some(ref mat) = self.materia {
            qb.push(" AND UPPER(r.des_mat_rec) LIKE ")
                .push_bind(format!("%{mat}%"));
        }
        if let Some(ref s) = self.sala {
            qb.push(" AND UPPER(r.sala) = ").push_bind(s.clone());
        }
    }
}

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match ScorecardFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut kpi_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint AS total,
                COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS reversiones,
                COUNT(*) FILTER (WHERE r.es_nulidad)::bigint AS nulidades,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY r.dias_res_eps) AS med_res_eps,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY r.dias_not_eps) AS med_not_eps,
                COUNT(*) FILTER (WHERE r.cumple_plazo_eps = true)::bigint AS cumple_cnt,
                COUNT(*) FILTER (WHERE r.cumple_plazo_eps IS NOT NULL)::bigint AS eval_plazo_cnt
         FROM trass_trassresolucion r WHERE ",
    );
    filter.push_where(&mut kpi_qb);
    let kr = match kpi_qb.build().fetch_one(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let total_res: i64 = kr.try_get("total").unwrap_or(0);
    let rev_cnt: i64 = kr.try_get("reversiones").unwrap_or(0);
    let nul_cnt: i64 = kr.try_get("nulidades").unwrap_or(0);
    let med_res: Option<f64> = kr.try_get("med_res_eps").ok().flatten();
    let med_not: Option<f64> = kr.try_get("med_not_eps").ok().flatten();
    let cumple_cnt: i64 = kr.try_get("cumple_cnt").unwrap_or(0);
    let eval_plazo: i64 = kr.try_get("eval_plazo_cnt").unwrap_or(0);

    let group_expr = if filter.consolidar_sedapal {
        "COALESCE(p.grupo_matriz, r.des_nom_rzn)"
    } else {
        "COALESCE(p.des_nom_rzn, r.des_nom_rzn)"
    };
    let mut eps_qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT MIN(r.eps_id)::bigint AS eps_id, {group_expr} AS eps,
                COUNT(*)::bigint AS total,
                COUNT(*) FILTER (WHERE r.es_fundado AND UPPER(r.des_fal) NOT LIKE '%PARTE%')::bigint AS fundados,
                COUNT(*) FILTER (WHERE UPPER(r.des_fal) LIKE '%PARTE%')::bigint AS fundados_parte,
                COUNT(*) FILTER (WHERE r.es_nulidad)::bigint AS nulos,
                COUNT(*) FILTER (WHERE r.des_fal = 'INFUNDADO')::bigint AS infundados,
                COUNT(*) FILTER (WHERE r.des_fal = 'IMPROCEDENTE')::bigint AS improcedentes,
                COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS reversiones,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY r.dias_res_eps) AS med_res_eps,
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY r.dias_not_eps) AS med_not_eps,
                COUNT(*) FILTER (WHERE r.cumple_plazo_eps = true)::bigint AS cumple_cnt,
                COUNT(*) FILTER (WHERE r.cumple_plazo_eps IS NOT NULL)::bigint AS eval_plazo_cnt
         FROM trass_trassresolucion r
         LEFT JOIN trass_trasseps p ON p.ide_prc = r.eps_id
         WHERE "
    ));
    filter.push_where(&mut eps_qb);
    eps_qb
        .push(format!(" GROUP BY {group_expr} HAVING COUNT(*) >= "))
        .push_bind(filter.min_n)
        .push(" ORDER BY (COUNT(*) FILTER (WHERE r.es_reversion))::float8 / GREATEST(COUNT(*), 1) DESC");

    let rows = match eps_qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let mut scorecard: Vec<Value> = Vec::with_capacity(rows.len());
    let mut mayor_reversion: Value = Value::Null;
    for r in rows {
        let tot: i64 = r.try_get("total").unwrap_or(0);
        let rev: i64 = r.try_get("reversiones").unwrap_or(0);
        let nul: i64 = r.try_get("nulos").unwrap_or(0);
        let fun: i64 = r.try_get("fundados").unwrap_or(0);
        let fp: i64 = r.try_get("fundados_parte").unwrap_or(0);
        let inf: i64 = r.try_get("infundados").unwrap_or(0);
        let imp: i64 = r.try_get("improcedentes").unwrap_or(0);
        let cp: i64 = r.try_get("cumple_cnt").unwrap_or(0);
        let ep: i64 = r.try_get("eval_plazo_cnt").unwrap_or(0);
        let tasa_rev = pct(rev as f64, tot as f64);
        let tasa_nul = pct(nul as f64, tot as f64);
        let cumpl_pct: Option<f64> = if ep > 0 { Some(pct(cp as f64, ep as f64)) } else { None };
        let score = compute_scorecard_compuesto(tasa_rev, tasa_nul, cumpl_pct);
        let m_res = r.try_get::<Option<f64>, _>("med_res_eps").ok().flatten().map(round2);
        let m_not = r.try_get::<Option<f64>, _>("med_not_eps").ok().flatten().map(round2);
        let item = json!({
            "eps_id": r.try_get::<Option<i64>, _>("eps_id").ok().flatten(),
            "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
            "total_resueltos": tot,
            "tasa_reversion_pct": tasa_rev,
            "tasa_nulidad_pct": tasa_nul,
            "cumplimiento_plazo_pct": cumpl_pct,
            "score_compuesto": score,
            "mediana_dias_res_eps": m_res,
            "mediana_dias_not_eps": m_not,
            "desglose_fallos": {
                "fundado": fun,
                "fundado_en_parte": fp,
                "nulo": nul,
                "infundado": inf,
                "improcedente": imp
            }
        });
        if mayor_reversion.is_null() {
            mayor_reversion = item.clone();
        }
        scorecard.push(item);
    }

    let med_total = match (med_res, med_not) {
        (Some(a), Some(b)) => Some(round2(a + b)),
        (Some(a), None) => Some(round2(a)),
        _ => None,
    };

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "kpis": {
                "total_resoluciones": total_res,
                "tasa_reversion_nacional_pct": pct(rev_cnt as f64, total_res as f64),
                "tasa_nulidad_nacional_pct": pct(nul_cnt as f64, total_res as f64),
                "mediana_dias_atencion_eps": med_total,
                "cumplimiento_plazo_nacional_pct": pct(cumple_cnt as f64, eval_plazo as f64),
                "eps_mayor_reversion": mayor_reversion
            },
            "eps_scorecard": scorecard
        }),
    )
}

pub async fn get_heatmap_eps_materia(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match ScorecardFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let group_expr = if filter.consolidar_sedapal {
        "COALESCE(p.grupo_matriz, r.des_nom_rzn)"
    } else {
        "COALESCE(p.des_nom_rzn, r.des_nom_rzn)"
    };
    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT {group_expr} AS eps, COALESCE(r.des_mat_rec, 'SIN MATERIA') AS materia,
                COUNT(*)::bigint AS total_resueltos,
                COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS reversiones,
                COUNT(*) FILTER (WHERE r.es_nulidad)::bigint AS nulidades
         FROM trass_trassresolucion r
         LEFT JOIN trass_trasseps p ON p.ide_prc = r.eps_id
         WHERE "
    ));
    filter.push_where(&mut qb);
    qb.push(format!(
        " GROUP BY {group_expr}, r.des_mat_rec ORDER BY total_resueltos DESC LIMIT 300"
    ));

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let cells: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let tot: i64 = r.try_get("total_resueltos").unwrap_or(0);
            let rev: i64 = r.try_get("reversiones").unwrap_or(0);
            let nul: i64 = r.try_get("nulidades").unwrap_or(0);
            json!({
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "materia": r.try_get::<String, _>("materia").unwrap_or_default(),
                "total_resueltos": tot,
                "tasa_reversion_pct": pct(rev as f64, tot as f64),
                "tasa_nulidad_pct": pct(nul as f64, tot as f64)
            })
        })
        .collect();

    json_response(&headers, &json!({ "api_version": API_VERSION, "cells": cells }))
}

pub async fn get_tendencia(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match ScorecardFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let gran = opt_str(&params, "granularidad").unwrap_or("trimestral").to_lowercase();
    let periodo_expr = match gran.as_str() {
        "trimestral" => "CONCAT(r.anio::text, '-T', r.trimestre::text)",
        "mensual" => "CONCAT(r.anio::text, '-', LPAD(r.mes::text, 2, '0'))",
        _ => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "granularidad debe ser trimestral o mensual.",
            )
        }
    };

    let mut nac_qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT {periodo_expr} AS periodo,
                COUNT(*)::bigint AS total,
                COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS rev
         FROM trass_trassresolucion r WHERE 1=1 "
    ));
    if let Some(d) = filter.desde {
        nac_qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = filter.hasta {
        nac_qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    nac_qb.push(" GROUP BY 1 ORDER BY 1");
    let nac_rows = nac_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
    let promedio_nacional: Vec<Value> = nac_rows
        .into_iter()
        .map(|r| {
            let t: i64 = r.try_get("total").unwrap_or(0);
            let rev: i64 = r.try_get("rev").unwrap_or(0);
            json!({
                "periodo": r.try_get::<String, _>("periodo").unwrap_or_default(),
                "total": t,
                "tasa_reversion_pct": pct(rev as f64, t as f64)
            })
        })
        .collect();

    let selected_ids: Vec<i64> = filter.eps_ids.into_iter().take(4).collect();
    let mut series_eps: Vec<Value> = Vec::new();
    if !selected_ids.is_empty() {
        let mut e_qb = QueryBuilder::<Postgres>::new(format!(
            "SELECT r.eps_id, COALESCE(p.des_nom_rzn, r.des_nom_rzn) AS eps,
                    {periodo_expr} AS periodo,
                    COUNT(*)::bigint AS total,
                    COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS rev
             FROM trass_trassresolucion r
             LEFT JOIN trass_trasseps p ON p.ide_prc = r.eps_id
             WHERE r.eps_id = ANY("
        ));
        e_qb.push_bind(selected_ids).push(")");
        if let Some(d) = filter.desde {
            e_qb.push(" AND r.fec_res >= ").push_bind(d);
        }
        if let Some(h) = filter.hasta {
            e_qb.push(" AND r.fec_res <= ").push_bind(h);
        }
        e_qb.push(" GROUP BY 1, 2, 3 ORDER BY 1, 3");
        let e_rows = e_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
        for r in e_rows {
            let t: i64 = r.try_get("total").unwrap_or(0);
            let rev: i64 = r.try_get("rev").unwrap_or(0);
            series_eps.push(json!({
                "eps_id": r.try_get::<Option<i64>, _>("eps_id").ok().flatten(),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "periodo": r.try_get::<String, _>("periodo").unwrap_or_default(),
                "total": t,
                "tasa_reversion_pct": pct(rev as f64, t as f64)
            }));
        }
    }

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "granularidad": gran,
            "promedio_nacional": promedio_nacional,
            "series_eps": series_eps
        }),
    )
}

pub async fn get_eps_ficha(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(eps_id): Path<i64>,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let desde = match parse_opt_date(opt_str(&params, "desde"), "desde") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let hasta = match parse_opt_date(opt_str(&params, "hasta"), "hasta") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (limit, offset) = match parse_pagination(&params, 50, 200) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let eps_row = sqlx::query(
        "SELECT des_nom_rzn, grupo_matriz FROM trass_trasseps WHERE ide_prc = $1",
    )
    .bind(eps_id)
    .fetch_optional(&state.pool)
    .await
    .ok()
    .flatten();
    let Some(eps_row) = eps_row else {
        return json_error(StatusCode::NOT_FOUND, "EPS no encontrada.");
    };
    let eps_name: String = eps_row.try_get("des_nom_rzn").unwrap_or_default();
    let grupo_matriz: String = eps_row.try_get("grupo_matriz").unwrap_or_default();
    let consolidar_default = grupo_matriz == "SEDAPAL";
    let consolidar = parse_bool_default(opt_str(&params, "consolidar_sedapal"), consolidar_default);

    let push_eps_scope = |qb: &mut QueryBuilder<'_, Postgres>| {
        if consolidar && !grupo_matriz.is_empty() {
            qb.push(" r.eps_id IN (SELECT ide_prc FROM trass_trasseps WHERE grupo_matriz = ")
                .push_bind(grupo_matriz.clone())
                .push(") ");
        } else {
            qb.push(" r.eps_id = ").push_bind(eps_id);
        }
    };

    let mut mot_qb = QueryBuilder::<Postgres>::new(
        "SELECT COALESCE(NULLIF(r.des_mot_fal, ''), 'NO ESPECIFICADO') AS motivo,
                r.des_fal AS fallo, COUNT(*)::bigint AS total
         FROM trass_trassresolucion r
         WHERE ",
    );
    push_eps_scope(&mut mot_qb);
    mot_qb.push(" AND r.es_reversion = true ");
    if let Some(d) = desde {
        mot_qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        mot_qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    mot_qb.push(" GROUP BY 1, 2 ORDER BY total DESC LIMIT 15");
    let mot_rows = mot_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
    let top_motivos: Vec<Value> = mot_rows
        .into_iter()
        .map(|r| {
            json!({
                "motivo": r.try_get::<String, _>("motivo").unwrap_or_default(),
                "fallo": r.try_get::<String, _>("fallo").unwrap_or_default(),
                "total": r.try_get::<i64, _>("total").unwrap_or(0)
            })
        })
        .collect();

    let mut count_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint FROM trass_trassresolucion r WHERE ",
    );
    push_eps_scope(&mut count_qb);
    if let Some(d) = desde {
        count_qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        count_qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await.unwrap_or(0);

    let mut res_qb = QueryBuilder::<Postgres>::new(
        "SELECT r.num_exp, r.fec_res::text AS fec_res, r.des_mat_rec, r.des_fal,
                r.des_mot_fal, r.sala, r.dias_tramite, r.dias_res_eps, r.dias_not_eps
         FROM trass_trassresolucion r WHERE ",
    );
    push_eps_scope(&mut res_qb);
    if let Some(d) = desde {
        res_qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        res_qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    res_qb
        .push(" ORDER BY r.fec_res DESC NULLS LAST LIMIT ")
        .push_bind(limit)
        .push(" OFFSET ")
        .push_bind(offset);
    let res_rows = match res_qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let resoluciones: Vec<Value> = res_rows
        .into_iter()
        .map(|r| {
            json!({
                "num_exp": r.try_get::<String, _>("num_exp").unwrap_or_default(),
                "fec_res": r.try_get::<Option<String>, _>("fec_res").ok().flatten(),
                "materia": r.try_get::<String, _>("des_mat_rec").unwrap_or_default(),
                "fallo": r.try_get::<String, _>("des_fal").unwrap_or_default(),
                "motivo": r.try_get::<String, _>("des_mot_fal").unwrap_or_default(),
                "sala": r.try_get::<String, _>("sala").unwrap_or_default(),
                "dias_tramite": r.try_get::<Option<f64>, _>("dias_tramite").ok().flatten(),
                "dias_res_eps": r.try_get::<Option<f64>, _>("dias_res_eps").ok().flatten(),
                "dias_not_eps": r.try_get::<Option<f64>, _>("dias_not_eps").ok().flatten()
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "eps_id": eps_id,
            "eps": if consolidar && !grupo_matriz.is_empty() { grupo_matriz } else { eps_name },
            "consolidar_sedapal": consolidar,
            "top_motivos": top_motivos,
            "total_resoluciones": total,
            "limit": limit,
            "offset": offset,
            "resoluciones": resoluciones
        }),
    )
}
