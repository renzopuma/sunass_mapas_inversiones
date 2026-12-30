use crate::common::{
    csv_response, db_err, json_error, json_response, opt_str, parse_opt_bool, parse_opt_i64,
    parse_opt_year, parse_pagination, pct, API_VERSION, AppState, MAX_EXPORT_ROWS,
};
use axum::{
    extract::{Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let anio = match parse_opt_year(opt_str(&params, "anio"), "anio") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let eps_id = match parse_opt_i64(opt_str(&params, "eps_id"), "eps_id") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut mc_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint AS total_mc,
                COUNT(*) FILTER (WHERE estado = 'IMPLEMENTADA TOTAL')::bigint AS impl_total,
                COUNT(*) FILTER (WHERE estado = 'IMPLEMENTADA PARCIAL')::bigint AS impl_parcial,
                COUNT(*) FILTER (WHERE estado = 'INCUMPLIDA')::bigint AS incumplidas,
                COUNT(*) FILTER (WHERE estado = 'EN PROCESO' AND fecha_vencimiento < CURRENT_DATE)::bigint AS vencidas_abiertas,
                COUNT(*) FILTER (WHERE estado = 'EN PROCESO' AND (fecha_vencimiento IS NULL OR fecha_vencimiento >= CURRENT_DATE))::bigint AS en_plazo,
                COUNT(*) FILTER (WHERE ind_alerta_90)::bigint AS alerta_90
         FROM trass_gsfmedidacorrectiva WHERE 1=1 ",
    );
    if let Some(a) = anio {
        mc_qb.push(" AND ano = ").push_bind(a as i16);
    }
    if let Some(e) = eps_id {
        mc_qb.push(" AND COALESCE(ide_eps, ide_prc) = ").push_bind(e);
    }
    let mr = match mc_qb.build().fetch_one(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let total_mc: i64 = mr.try_get("total_mc").unwrap_or(0);
    let impl_total: i64 = mr.try_get("impl_total").unwrap_or(0);
    let impl_parcial: i64 = mr.try_get("impl_parcial").unwrap_or(0);
    let incumplidas: i64 = mr.try_get("incumplidas").unwrap_or(0);
    let vencidas_abiertas: i64 = mr.try_get("vencidas_abiertas").unwrap_or(0);
    let en_plazo: i64 = mr.try_get("en_plazo").unwrap_or(0);
    let alerta_90: i64 = mr.try_get("alerta_90").unwrap_or(0);

    // Embudo por año
    let funnel_rows = sqlx::query(
        "SELECT ano,
                CASE WHEN estado = 'EN PROCESO' AND fecha_vencimiento < CURRENT_DATE THEN 'EN PROCESO (VENCIDA)'
                     WHEN estado = 'EN PROCESO' THEN 'EN PROCESO (EN PLAZO)'
                     ELSE estado END AS categoria,
                COUNT(*)::bigint AS total
         FROM trass_gsfmedidacorrectiva
         GROUP BY 1, 2 ORDER BY 1, 2",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let embudo_mc: Vec<Value> = funnel_rows
        .into_iter()
        .map(|r| {
            json!({
                "ano": r.try_get::<i16, _>("ano").unwrap_or(0),
                "estado": r.try_get::<String, _>("categoria").unwrap_or_default(),
                "total": r.try_get::<i64, _>("total").unwrap_or(0)
            })
        })
        .collect();

    // Top conceptos y EPS con MC vencidas
    let top_conceptos_rows = sqlx::query(
        "SELECT COALESCE(NULLIF(obs_inicial, ''), tipo_concepto, 'SIN CONCEPTO') AS concepto,
                COUNT(*)::bigint AS total
         FROM trass_gsfmedidacorrectiva
         WHERE estado IN ('EN PROCESO', 'IMPLEMENTADA PARCIAL') AND fecha_vencimiento < CURRENT_DATE
         GROUP BY 1 ORDER BY total DESC LIMIT 10",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let top_conceptos_vencidas: Vec<Value> = top_conceptos_rows
        .into_iter()
        .map(|r| {
            json!({
                "concepto": r.try_get::<String, _>("concepto").unwrap_or_default(),
                "total": r.try_get::<i64, _>("total").unwrap_or(0)
            })
        })
        .collect();

    let top_eps_rows = sqlx::query(
        "SELECT COALESCE(NULLIF(ps.des_nom_rzn, ''), 'NO VINCULADA A EPS') AS eps,
                COUNT(*)::bigint AS total
         FROM trass_gsfmedidacorrectiva m
         LEFT JOIN trass_trasseps ps ON ps.ide_prc = m.eps_sancionada_id
         WHERE m.estado IN ('EN PROCESO', 'IMPLEMENTADA PARCIAL') AND m.fecha_vencimiento < CURRENT_DATE
         GROUP BY 1 ORDER BY total DESC LIMIT 10",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let top_eps_vencidas: Vec<Value> = top_eps_rows
        .into_iter()
        .map(|r| {
            json!({
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "total": r.try_get::<i64, _>("total").unwrap_or(0)
            })
        })
        .collect();

    // Evolución Supervisiones y Fiscalizaciones (EPS vs No EPS)
    let evol_rows = sqlx::query(
        "WITH sup AS (
            SELECT ano,
                   COUNT(*) FILTER (WHERE NOT es_no_eps)::bigint AS sup_eps,
                   COUNT(*) FILTER (WHERE es_no_eps)::bigint AS sup_no_eps,
                   COUNT(*) FILTER (WHERE cumple_plazo_informe = true)::bigint AS cumple_sup,
                   COUNT(*) FILTER (WHERE cumple_plazo_informe IS NOT NULL)::bigint AS eval_sup
            FROM trass_gsfexpedientesupervision GROUP BY 1
        ), fis AS (
            SELECT ano,
                   COUNT(*) FILTER (WHERE NOT es_no_eps)::bigint AS fis_eps,
                   COUNT(*) FILTER (WHERE es_no_eps)::bigint AS fis_no_eps
            FROM trass_gsfexpedientefiscalizacion GROUP BY 1
        )
        SELECT COALESCE(s.ano, f.ano) AS ano,
               COALESCE(s.sup_eps, 0)::bigint AS sup_eps,
               COALESCE(s.sup_no_eps, 0)::bigint AS sup_no_eps,
               COALESCE(s.cumple_sup, 0)::bigint AS cumple_sup,
               COALESCE(s.eval_sup, 0)::bigint AS eval_sup,
               COALESCE(f.fis_eps, 0)::bigint AS fis_eps,
               COALESCE(f.fis_no_eps, 0)::bigint AS fis_no_eps
        FROM sup s FULL OUTER JOIN fis f ON f.ano = s.ano
        ORDER BY 1",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();

    let mut tot_sup = 0_i64;
    let mut tot_fis = 0_i64;
    let evolucion_sup_fis: Vec<Value> = evol_rows
        .into_iter()
        .map(|r| {
            let ano: i16 = r.try_get("ano").unwrap_or(0);
            let se: i64 = r.try_get("sup_eps").unwrap_or(0);
            let sn: i64 = r.try_get("sup_no_eps").unwrap_or(0);
            let fe: i64 = r.try_get("fis_eps").unwrap_or(0);
            let fn_: i64 = r.try_get("fis_no_eps").unwrap_or(0);
            let cs: i64 = r.try_get("cumple_sup").unwrap_or(0);
            let es: i64 = r.try_get("eval_sup").unwrap_or(0);
            if anio.is_none() || anio == Some(ano as i32) {
                tot_sup += se + sn;
                tot_fis += fe + fn_;
            }
            json!({
                "ano": ano,
                "supervisiones_eps": se,
                "supervisiones_no_eps": sn,
                "fiscalizaciones_eps": fe,
                "fiscalizaciones_no_eps": fn_,
                "cumplimiento_plazo_informe_pct": pct(cs as f64, es as f64)
            })
        })
        .collect();

    let ultimo_ciclo = sqlx::query(
        "SELECT des_per, des_uni_crt, tot_exp, sel_exp
         FROM trass_supposciclo
         ORDER BY fec_pro DESC NULLS LAST, ide_reg DESC LIMIT 1",
    )
    .fetch_optional(&state.pool)
    .await
    .ok()
    .flatten()
    .map(|r| {
        let te: i32 = r.try_get("tot_exp").unwrap_or(0);
        let se: i32 = r.try_get("sel_exp").unwrap_or(0);
        json!({
            "periodo": r.try_get::<String, _>("des_per").unwrap_or_default(),
            "unidad": r.try_get::<String, _>("des_uni_crt").unwrap_or_default(),
            "tot_exp": te,
            "sel_exp": se,
            "cobertura_muestral_pct": pct(se as f64, te as f64)
        })
    });

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "kpis": {
                "total_mc": total_mc,
                "mc_vencidas_abiertas": vencidas_abiertas,
                "mc_en_plazo": en_plazo,
                "mc_implementada_total": impl_total,
                "mc_implementada_parcial": impl_parcial,
                "mc_incumplidas": incumplidas,
                "pct_implementacion_efectiva": pct(impl_total as f64, total_mc as f64),
                "mc_alerta_90": alerta_90,
                "total_supervisiones": tot_sup,
                "total_fiscalizaciones": tot_fis,
                "ultimo_ciclo_sup_pos": ultimo_ciclo
            },
            "embudo_mc": embudo_mc,
            "top_conceptos_vencidas": top_conceptos_vencidas,
            "top_eps_vencidas": top_eps_vencidas,
            "evolucion_sup_fis": evolucion_sup_fis
        }),
    )
}

async fn query_mc_alertas(
    pool: &sqlx::PgPool,
    params: &HashMap<String, String>,
    limit: i64,
    offset: i64,
) -> Result<(i64, Vec<sqlx::postgres::PgRow>), String> {
    let anio = parse_opt_year(opt_str(params, "anio"), "anio")?;
    let eps_id = parse_opt_i64(opt_str(params, "eps_id"), "eps_id")?;
    let solo_vencidas = parse_opt_bool(opt_str(params, "solo_vencidas"));
    let solo_alerta_90 = parse_opt_bool(opt_str(params, "solo_alerta_90"));
    let estado = opt_str(params, "estado").map(|s| s.to_uppercase());
    let q = opt_str(params, "q").map(|s| s.to_uppercase());

    let push_filters = |qb: &mut QueryBuilder<'_, Postgres>| {
        qb.push(" 1=1 ");
        if let Some(a) = anio {
            qb.push(" AND m.ano = ").push_bind(a as i16);
        }
        if let Some(e) = eps_id {
            qb.push(" AND COALESCE(m.ide_eps, m.ide_prc) = ").push_bind(e);
        }
        if let Some(ref est) = estado {
            qb.push(" AND UPPER(m.estado) = ").push_bind(est.clone());
        }
        if solo_vencidas {
            qb.push(" AND m.estado IN ('EN PROCESO', 'IMPLEMENTADA PARCIAL') AND m.fecha_vencimiento < CURRENT_DATE ");
        }
        if solo_alerta_90 {
            qb.push(" AND m.ind_alerta_90 = true ");
        }
        if let Some(ref qq) = q {
            let pat = format!("%{qq}%");
            qb.push(" AND (UPPER(m.numero) LIKE ")
                .push_bind(pat.clone())
                .push(" OR UPPER(m.obs_inicial) LIKE ")
                .push_bind(pat.clone())
                .push(" OR UPPER(COALESCE(ps.des_nom_rzn, pu.des_nom_rzn, '')) LIKE ")
                .push_bind(pat)
                .push(")");
        }
    };

    let mut cqb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*)::bigint FROM trass_gsfmedidacorrectiva m
         LEFT JOIN trass_trasseps ps ON ps.ide_prc = m.eps_sancionada_id
         LEFT JOIN trass_trasseps pu ON pu.ide_prc = m.eps_id WHERE ",
    );
    push_filters(&mut cqb);
    let total: i64 = cqb
        .build_query_scalar()
        .fetch_one(pool)
        .await
        .map_err(|e| format!("DB error: {e}"))?;

    let mut dqb = QueryBuilder::<Postgres>::new(
        "SELECT m.ano, m.numero, m.proceso,
                COALESCE(NULLIF(ps.des_nom_rzn, ''), 'NO VINCULADA A EPS') AS eps,
                COALESCE(NULLIF(pu.des_nom_rzn, ''), m.ide_prc::text) AS unidad_sunass,
                m.tipo_concepto, m.obs_inicial, m.estado, m.plazo, m.plazo_amplia,
                m.fecha_vencimiento::text AS fecha_vencimiento,
                m.fecha_max_emision_res::text AS fecha_max_emision_res,
                m.ind_alerta, m.ind_alerta_90,
                (m.estado IN ('EN PROCESO', 'IMPLEMENTADA PARCIAL') AND m.fecha_vencimiento < CURRENT_DATE) AS vencida_abierta
         FROM trass_gsfmedidacorrectiva m
         LEFT JOIN trass_trasseps ps ON ps.ide_prc = m.eps_sancionada_id
         LEFT JOIN trass_trasseps pu ON pu.ide_prc = m.eps_id WHERE ",
    );
    push_filters(&mut dqb);
    dqb.push(" ORDER BY m.ind_alerta_90 DESC, m.fecha_vencimiento ASC NULLS LAST LIMIT ")
        .push_bind(limit)
        .push(" OFFSET ")
        .push_bind(offset);

    let rows = dqb
        .build()
        .fetch_all(pool)
        .await
        .map_err(|e| format!("DB error: {e}"))?;
    Ok((total, rows))
}

pub async fn get_mc_alertas(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let (limit, offset) = match parse_pagination(&params, 50, 200) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (total, rows) = match query_mc_alertas(&state.pool, &params, limit, offset).await {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let items: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "ano": r.try_get::<i16, _>("ano").unwrap_or(0),
                "numero": r.try_get::<String, _>("numero").unwrap_or_default(),
                "proceso": r.try_get::<String, _>("proceso").unwrap_or_default(),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "unidad_sunass": r.try_get::<String, _>("unidad_sunass").unwrap_or_default(),
                "tipo_concepto": r.try_get::<String, _>("tipo_concepto").unwrap_or_default(),
                "obs_inicial": r.try_get::<String, _>("obs_inicial").unwrap_or_default(),
                "estado": r.try_get::<String, _>("estado").unwrap_or_default(),
                "plazo": r.try_get::<Option<i32>, _>("plazo").ok().flatten(),
                "plazo_amplia": r.try_get::<Option<i32>, _>("plazo_amplia").ok().flatten(),
                "fecha_vencimiento": r.try_get::<Option<String>, _>("fecha_vencimiento").ok().flatten(),
                "fecha_max_emision_res": r.try_get::<Option<String>, _>("fecha_max_emision_res").ok().flatten(),
                "ind_alerta": r.try_get::<bool, _>("ind_alerta").unwrap_or(false),
                "ind_alerta_90": r.try_get::<bool, _>("ind_alerta_90").unwrap_or(false),
                "vencida_abierta": r.try_get::<bool, _>("vencida_abierta").unwrap_or(false)
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items
        }),
    )
}

pub async fn export_mc_alertas_csv(
    State(state): State<AppState>,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let (_, rows) = match query_mc_alertas(&state.pool, &params, MAX_EXPORT_ROWS, 0).await {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let out: Vec<Vec<String>> = rows
        .into_iter()
        .map(|r| {
            vec![
                r.try_get::<i16, _>("ano").unwrap_or(0).to_string(),
                r.try_get::<String, _>("numero").unwrap_or_default(),
                r.try_get::<String, _>("eps").unwrap_or_default(),
                r.try_get::<String, _>("tipo_concepto").unwrap_or_default(),
                r.try_get::<String, _>("estado").unwrap_or_default(),
                r.try_get::<Option<String>, _>("fecha_vencimiento").ok().flatten().unwrap_or_default(),
                r.try_get::<Option<String>, _>("fecha_max_emision_res").ok().flatten().unwrap_or_default(),
                r.try_get::<bool, _>("ind_alerta_90").unwrap_or(false).to_string(),
            ]
        })
        .collect();

    csv_response(
        "gsf_mc_alertas.csv",
        &[
            "ANO", "NUMERO", "EPS", "TIPO_CONCEPTO", "ESTADO",
            "FECHA_VENCIMIENTO", "FECHA_MAX_EMISION_RES", "ALERTA_90",
        ],
        &out,
    )
}

pub async fn get_supervision_positiva(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let periodo = opt_str(&params, "periodo");
    let unidad = opt_str(&params, "unidad").map(|s| s.to_uppercase());
    let eps_id = match parse_opt_i64(opt_str(&params, "eps_id"), "eps_id") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut cqb = QueryBuilder::<Postgres>::new(
        "SELECT ide_reg, des_per, des_uni_crt, fec_pro::text AS fec_pro, tot_exp, sel_exp
         FROM trass_supposciclo WHERE 1=1 ",
    );
    if let Some(p) = periodo.filter(|s| *s != "all") {
        cqb.push(" AND des_per = ").push_bind(p.to_string());
    }
    if let Some(ref u) = unidad {
        cqb.push(" AND UPPER(des_uni_crt) = ").push_bind(u.clone());
    }
    cqb.push(" ORDER BY fec_pro DESC NULLS LAST, ide_reg DESC");

    let ciclos_rows = match cqb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let mut ciclos: Vec<Value> = Vec::with_capacity(ciclos_rows.len());
    for r in ciclos_rows {
        let ide_reg: i64 = r.try_get("ide_reg").unwrap_or(0);
        let te: i32 = r.try_get("tot_exp").unwrap_or(0);
        let se: i32 = r.try_get("sel_exp").unwrap_or(0);
        let mut dqb = QueryBuilder::<Postgres>::new(
            "SELECT des_eps, total_det, seleccionados_det, procesados_det
             FROM trass_supposdetalleeps WHERE ciclo_id = ",
        );
        dqb.push_bind(ide_reg);
        if let Some(e) = eps_id {
            dqb.push(" AND eps_id = ").push_bind(e);
        }
        dqb.push(" ORDER BY total_det DESC LIMIT 30");
        let drows = dqb.build().fetch_all(&state.pool).await.unwrap_or_default();
        let por_eps: Vec<Value> = drows
            .into_iter()
            .map(|d| {
                let td: i32 = d.try_get("total_det").unwrap_or(0);
                let pd: i32 = d.try_get("procesados_det").unwrap_or(0);
                json!({
                    "eps": d.try_get::<String, _>("des_eps").unwrap_or_default(),
                    "total_det": td,
                    "seleccionados_det": d.try_get::<i32, _>("seleccionados_det").unwrap_or(0),
                    "procesados_det": pd,
                    "tasa_cierre_pct": pct(pd as f64, td as f64)
                })
            })
            .collect();

        ciclos.push(json!({
            "ide_reg": ide_reg,
            "periodo": r.try_get::<String, _>("des_per").unwrap_or_default(),
            "unidad": r.try_get::<String, _>("des_uni_crt").unwrap_or_default(),
            "fec_pro": r.try_get::<Option<String>, _>("fec_pro").ok().flatten(),
            "tot_exp": te,
            "sel_exp": se,
            "cobertura_muestral_pct": pct(se as f64, te as f64),
            "por_eps": por_eps
        }));
    }

    json_response(&headers, &json!({ "api_version": API_VERSION, "ciclos": ciclos }))
}

pub async fn get_poi_historico(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let anio = match parse_opt_year(opt_str(&params, "anio"), "anio") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let unidad = opt_str(&params, "unidad").map(|s| s.to_uppercase());
    let eps_id = match parse_opt_i64(opt_str(&params, "eps_id"), "eps_id") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut qb = QueryBuilder::<Postgres>::new(
        "SELECT h.ano, h.mes, h.des_uni_crt AS unidad,
                COALESCE(p.des_nom_rzn, 'TODAS') AS eps,
                SUM(h.num_ejecuta)::bigint AS ejecutadas,
                SUM(h.num_poblaciona)::bigint AS poblacion_beneficiada
         FROM trass_gsfpoiactividadhistorico h
         LEFT JOIN trass_trasseps p ON p.ide_prc = h.eps_id
         WHERE h.ano <= 2025 ",
    );
    if let Some(a) = anio {
        qb.push(" AND h.ano = ").push_bind(a as i16);
    }
    if let Some(ref u) = unidad {
        qb.push(" AND UPPER(h.des_uni_crt) = ").push_bind(u.clone());
    }
    if let Some(e) = eps_id {
        qb.push(" AND h.eps_id = ").push_bind(e);
    }
    qb.push(" GROUP BY 1, 2, 3, 4 ORDER BY 1 DESC, 2 DESC LIMIT 500");

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let items: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "ano": r.try_get::<i16, _>("ano").unwrap_or(0),
                "mes": r.try_get::<i16, _>("mes").unwrap_or(0),
                "unidad": r.try_get::<String, _>("unidad").unwrap_or_default(),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "ejecutadas": r.try_get::<i64, _>("ejecutadas").unwrap_or(0),
                "poblacion_beneficiada": r.try_get::<i64, _>("poblacion_beneficiada").unwrap_or(0)
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "nota": "Pestaña histórica POI hasta 2025 (GSF_REG_ACTIVIDAD sin registros en 2026).",
            "items": items
        }),
    )
}
