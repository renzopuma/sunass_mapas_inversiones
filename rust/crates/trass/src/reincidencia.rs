use crate::common::{
    db_err, json_error, json_response, opt_str, parse_opt_date, parse_opt_i32, parse_opt_i64,
    parse_pagination, pct, API_VERSION, AppState,
};
use axum::{
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::NaiveTime;
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

fn parse_ventana(params: &HashMap<String, String>) -> Result<i16, String> {
    match opt_str(params, "ventana").unwrap_or("12m") {
        "12m" | "12" => Ok(12),
        "24m" | "24" => Ok(24),
        "all" | "0" => Ok(0),
        other => Err(format!("ventana inválida: '{other}'. Use 12m, 24m o all.")),
    }
}

fn push_reinc_filters(
    qb: &mut QueryBuilder<'_, Postgres>,
    ventana: i16,
    params: &HashMap<String, String>,
) -> Result<(), String> {
    let min_exp = parse_opt_i32(opt_str(params, "min_exp"), "min_exp")?.unwrap_or(2);
    qb.push(" r.ventana_meses = ").push_bind(ventana);
    qb.push(" AND r.n_expedientes >= ").push_bind(min_exp);
    if let Some(eps_id) = parse_opt_i64(opt_str(params, "eps_id"), "eps_id")? {
        qb.push(" AND r.eps_id = ").push_bind(eps_id);
    }
    if let Some(ubi) = opt_str(params, "ubigeo") {
        qb.push(" AND r.cod_ubi = ").push_bind(ubi.to_string());
    }
    if let Some(mat) = opt_str(params, "materia") {
        qb.push(" AND UPPER(r.materia_predominante) LIKE ")
            .push_bind(format!("%{}%", mat.to_uppercase()));
    }
    if let Some(alerta) = opt_str(params, "tipo_alerta") {
        match alerta.to_lowercase().as_str() {
            "todos" | "" => {}
            "cronicos" => {
                qb.push(" AND r.nivel_reincidencia = 'CRONICO'");
            }
            "post_fundado" => {
                qb.push(" AND r.reincidencia_post_fundado = true");
            }
            "duplicados" => {
                qb.push(" AND (r.tiene_duplicados = true OR r.posible_acumulable = true)");
            }
            other => {
                return Err(format!(
                    "tipo_alerta inválido: '{other}'. Use todos, cronicos, post_fundado o duplicados."
                ))
            }
        }
    }
    Ok(())
}

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let ventana = match parse_ventana(&params) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut kpi_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint AS total_reinc_sum,
                COALESCE(SUM(r.n_expedientes), 0)::bigint AS exp_reincidentes,
                COUNT(*) FILTER (WHERE r.nivel_reincidencia = 'CRONICO')::bigint AS cronicos,
                COALESCE(SUM(r.n_expedientes) FILTER (WHERE r.nivel_reincidencia = 'CRONICO'), 0)::bigint AS exp_cronicos,
                COUNT(*) FILTER (WHERE r.reincidencia_post_fundado)::bigint AS post_fundado,
                COUNT(*) FILTER (WHERE r.tiene_duplicados OR r.posible_acumulable)::bigint AS duplicados
         FROM trass_trassreincidenciasuministro r WHERE ",
    );
    if let Err(e) = push_reinc_filters(&mut kpi_qb, ventana, &params) {
        return json_error(StatusCode::BAD_REQUEST, e);
    }
    let kr = match kpi_qb.build().fetch_one(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let total_exp_all: i64 = sqlx::query_scalar(
        "SELECT COUNT(*)::bigint FROM trass_trassexpediente WHERE ind_ent_sal = '1'",
    )
    .fetch_one(&state.pool)
    .await
    .unwrap_or(0);

    let exp_reinc: i64 = kr.try_get("exp_reincidentes").unwrap_or(0);
    let cronicos: i64 = kr.try_get("cronicos").unwrap_or(0);
    let exp_cronicos: i64 = kr.try_get("exp_cronicos").unwrap_or(0);
    let post_fundado: i64 = kr.try_get("post_fundado").unwrap_or(0);
    let duplicados: i64 = kr.try_get("duplicados").unwrap_or(0);

    // Ranking EPS
    let mut rank_qb = QueryBuilder::<Postgres>::new(
        "SELECT p.ide_prc, p.des_nom_rzn AS eps,
                COUNT(*)::bigint AS suministros_reincidentes,
                COUNT(*) FILTER (WHERE r.nivel_reincidencia = 'CRONICO')::bigint AS cronicos,
                COALESCE(SUM(r.n_expedientes), 0)::bigint AS expedientes_reincidentes
         FROM trass_trassreincidenciasuministro r
         JOIN trass_trasseps p ON p.ide_prc = r.eps_id
         WHERE ",
    );
    let _ = push_reinc_filters(&mut rank_qb, ventana, &params);
    rank_qb.push(" GROUP BY p.ide_prc, p.des_nom_rzn ORDER BY expedientes_reincidentes DESC LIMIT 20");
    let rank_rows = rank_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
    let ranking_eps: Vec<Value> = rank_rows
        .into_iter()
        .map(|r| {
            json!({
                "eps_id": r.try_get::<i64, _>("ide_prc").unwrap_or(0),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "suministros_reincidentes": r.try_get::<i64, _>("suministros_reincidentes").unwrap_or(0),
                "cronicos": r.try_get::<i64, _>("cronicos").unwrap_or(0),
                "expedientes_reincidentes": r.try_get::<i64, _>("expedientes_reincidentes").unwrap_or(0)
            })
        })
        .collect();

    // Curva de Pareto (1, 2, 3, 4, 5+ expedientes)
    let pareto_rows = sqlx::query(
        "SELECT LEAST(n_exp, 5)::int AS bucket, COUNT(*)::bigint AS suministros, SUM(n_exp)::bigint AS expedientes
         FROM (
            SELECT eps_id, cod_sum, COUNT(*)::bigint AS n_exp
            FROM trass_trassexpediente
            WHERE ind_ent_sal = '1' AND cod_sum <> ''
            GROUP BY eps_id, cod_sum
         ) t
         GROUP BY 1 ORDER BY 1",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let pareto_total: i64 = pareto_rows
        .iter()
        .map(|r| r.try_get::<i64, _>("expedientes").unwrap_or(0))
        .sum();
    let mut acum = 0_i64;
    let pareto: Vec<Value> = pareto_rows
        .into_iter()
        .map(|r| {
            let b: i32 = r.try_get("bucket").unwrap_or(1);
            let e: i64 = r.try_get("expedientes").unwrap_or(0);
            acum += e;
            json!({
                "etiqueta": if b >= 5 { "5+".to_string() } else { b.to_string() },
                "suministros": r.try_get::<i64, _>("suministros").unwrap_or(0),
                "expedientes": e,
                "pct_acumulado": pct(acum as f64, pareto_total as f64)
            })
        })
        .collect();

    // Matriz EPS x Materia
    let mut mat_qb = QueryBuilder::<Postgres>::new(
        "SELECT p.des_nom_rzn AS eps, r.materia_predominante AS materia,
                COUNT(*)::bigint AS suministros,
                SUM(r.n_expedientes)::bigint AS expedientes
         FROM trass_trassreincidenciasuministro r
         JOIN trass_trasseps p ON p.ide_prc = r.eps_id
         WHERE ",
    );
    let _ = push_reinc_filters(&mut mat_qb, ventana, &params);
    mat_qb.push(" GROUP BY p.des_nom_rzn, r.materia_predominante ORDER BY expedientes DESC LIMIT 100");
    let mat_rows = mat_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
    let matriz_eps_materia: Vec<Value> = mat_rows
        .into_iter()
        .map(|r| {
            json!({
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "materia": r.try_get::<String, _>("materia").unwrap_or_default(),
                "suministros": r.try_get::<i64, _>("suministros").unwrap_or(0),
                "expedientes": r.try_get::<i64, _>("expedientes").unwrap_or(0)
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "ventana_meses": ventana,
            "kpis": {
                "pct_expedientes_reincidentes": pct(exp_reinc as f64, total_exp_all as f64),
                "expedientes_reincidentes": exp_reinc,
                "puntos_cronicos": cronicos,
                "expedientes_en_cronicos": exp_cronicos,
                "casos_post_fallo_fundado": post_fundado,
                "duplicados_o_acumulables": duplicados
            },
            "ranking_eps": ranking_eps,
            "curva_pareto": pareto,
            "matriz_eps_materia": matriz_eps_materia
        }),
    )
}

pub async fn get_puntos_cronicos(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let ventana = match parse_ventana(&params) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (limit, offset) = match parse_pagination(&params, 50, 200) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let order_col = match opt_str(&params, "sort").unwrap_or("n_expedientes") {
        "n_expedientes" => "r.n_expedientes",
        "ultimo_ingreso" => "r.ultimo_ingreso",
        "n_fundados_previos" => "r.n_fundados_previos",
        "dias_promedio" => "r.dias_promedio_entre_reclamos",
        _ => "r.n_expedientes",
    };
    let order_dir = match opt_str(&params, "order").unwrap_or("desc").to_lowercase().as_str() {
        "asc" => "ASC",
        _ => "DESC",
    };

    let mut count_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint FROM trass_trassreincidenciasuministro r WHERE ",
    );
    if let Err(e) = push_reinc_filters(&mut count_qb, ventana, &params) {
        return json_error(StatusCode::BAD_REQUEST, e);
    }
    let total: i64 = match count_qb.build_query_scalar().fetch_one(&state.pool).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };

    let mut data_qb = QueryBuilder::<Postgres>::new(
        "SELECT r.eps_id, p.des_nom_rzn AS eps, r.cod_sum, r.dir_sum, r.cod_ubi, r.distrito,
                r.n_expedientes, r.nivel_reincidencia, r.reincidencia_post_fundado,
                r.n_fundados_previos, r.tiene_duplicados, r.posible_acumulable,
                r.dias_promedio_entre_reclamos, r.materia_predominante,
                r.ultimo_ingreso::date::text AS ultimo_ingreso
         FROM trass_trassreincidenciasuministro r
         JOIN trass_trasseps p ON p.ide_prc = r.eps_id
         WHERE ",
    );
    let _ = push_reinc_filters(&mut data_qb, ventana, &params);
    data_qb
        .push(format!(" ORDER BY {order_col} {order_dir} NULLS LAST LIMIT "))
        .push_bind(limit)
        .push(" OFFSET ")
        .push_bind(offset);

    let rows = match data_qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let items: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "eps_id": r.try_get::<i64, _>("eps_id").unwrap_or(0),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "cod_sum": r.try_get::<String, _>("cod_sum").unwrap_or_default(),
                "dir_sum": r.try_get::<String, _>("dir_sum").unwrap_or_default(),
                "cod_ubi": r.try_get::<String, _>("cod_ubi").unwrap_or_default(),
                "distrito": r.try_get::<String, _>("distrito").unwrap_or_default(),
                "n_expedientes": r.try_get::<i32, _>("n_expedientes").unwrap_or(0),
                "nivel_reincidencia": r.try_get::<String, _>("nivel_reincidencia").unwrap_or_default(),
                "reincidencia_post_fundado": r.try_get::<bool, _>("reincidencia_post_fundado").unwrap_or(false),
                "n_fundados_previos": r.try_get::<i32, _>("n_fundados_previos").unwrap_or(0),
                "tiene_duplicados": r.try_get::<bool, _>("tiene_duplicados").unwrap_or(false),
                "posible_acumulable": r.try_get::<bool, _>("posible_acumulable").unwrap_or(false),
                "dias_promedio_entre_reclamos": r.try_get::<Option<f64>, _>("dias_promedio_entre_reclamos").ok().flatten(),
                "materia_predominante": r.try_get::<String, _>("materia_predominante").unwrap_or_default(),
                "ultimo_ingreso": r.try_get::<Option<String>, _>("ultimo_ingreso").ok().flatten()
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "ventana_meses": ventana,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items
        }),
    )
}

pub async fn get_suministro_timeline(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path((eps_id, cod_sum)): Path<(i64, String)>,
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

    let mut qb = QueryBuilder::<Postgres>::new(
        "SELECT e.ide_exp, e.num_exp, e.fec_ing::date::text AS fec_ing, e.es_duplicado,
                COALESCE(ta.des_tip_asu, '') AS tipo_asunto,
                COALESCE(m.des_mat_rec, '') AS materia,
                COALESCE(res.des_fal, 'PENDIENTE') AS fallo,
                res.fec_res::text AS fec_res,
                COALESCE(p.des_nom_rzn, '') AS eps,
                COALESCE(s.dir_sum, '') AS dir_sum,
                ARRAY(SELECT mr.ide_prd FROM trass_trassmesreclamado mr WHERE mr.expediente_id = e.ide_exp ORDER BY mr.ide_prd) AS periodos
         FROM trass_trassexpediente e
         LEFT JOIN trass_trasssuministro s ON s.ide_sum = e.suministro_id
         LEFT JOIN trass_trasseps p ON p.ide_prc = e.eps_id
         LEFT JOIN trass_trasstipoasunto ta ON ta.ide_tip_asu = e.tipo_asunto_id
         LEFT JOIN trass_trassmateriareclamo m ON m.ide_mat_rec = e.materia_id
         LEFT JOIN trass_trassresolucion res ON res.num_exp = e.num_exp
         WHERE e.eps_id = ",
    );
    qb.push_bind(eps_id)
        .push(" AND e.cod_sum = ")
        .push_bind(cod_sum.clone());
    if let Some(d) = desde {
        qb.push(" AND e.fec_ing >= ")
            .push_bind(d.and_time(NaiveTime::MIN).and_utc());
    }
    if let Some(h) = hasta {
        qb.push(" AND e.fec_ing <= ")
            .push_bind(h.and_hms_opt(23, 59, 59).unwrap().and_utc());
    }
    qb.push(" ORDER BY e.fec_ing ASC, e.ide_exp ASC");

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    if rows.is_empty() {
        return json_error(
            StatusCode::NOT_FOUND,
            "No se encontraron expedientes para el suministro indicado.",
        );
    }

    let eps_name: String = rows[0].try_get("eps").unwrap_or_default();
    let dir_sum: String = rows[0].try_get("dir_sum").unwrap_or_default();
    let eventos: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "ide_exp": r.try_get::<i64, _>("ide_exp").unwrap_or(0),
                "num_exp": r.try_get::<String, _>("num_exp").unwrap_or_default(),
                "fec_ing": r.try_get::<String, _>("fec_ing").unwrap_or_default(),
                "es_duplicado": r.try_get::<bool, _>("es_duplicado").unwrap_or(false),
                "tipo_asunto": r.try_get::<String, _>("tipo_asunto").unwrap_or_default(),
                "materia": r.try_get::<String, _>("materia").unwrap_or_default(),
                "fallo": r.try_get::<String, _>("fallo").unwrap_or_default(),
                "fec_res": r.try_get::<Option<String>, _>("fec_res").ok().flatten(),
                "periodos_reclamados": r.try_get::<Vec<String>, _>("periodos").unwrap_or_default()
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "eps_id": eps_id,
            "eps": eps_name,
            "cod_sum": cod_sum,
            "dir_sum": dir_sum,
            "total_expedientes": eventos.len(),
            "timeline": eventos
        }),
    )
}
