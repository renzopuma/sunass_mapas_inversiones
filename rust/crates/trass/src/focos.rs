use crate::common::{
    csv_response, db_err, geojson_response, json_error, json_response, opt_str, parse_bool_default,
    parse_opt_date, parse_opt_i32, parse_opt_i64, parse_pagination, pct, round2, API_VERSION,
    AppState, MAX_EXPORT_ROWS,
};
use axum::{
    extract::{Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::{NaiveDate, NaiveTime};
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

struct FocosFilter {
    desde: Option<NaiveDate>,
    hasta: Option<NaiveDate>,
    departamento: Option<String>,
    provincia: Option<String>,
    distrito: Option<String>,
    eps_id: Option<i64>,
    tipo_asunto: Option<i32>,
    materia: Option<String>,
    q: Option<String>,
    consolidar_sedapal: bool,
}

impl FocosFilter {
    fn from_params(p: &HashMap<String, String>) -> Result<Self, String> {
        Ok(Self {
            desde: parse_opt_date(opt_str(p, "desde"), "desde")?,
            hasta: parse_opt_date(opt_str(p, "hasta"), "hasta")?,
            departamento: opt_str(p, "departamento").map(|s| s.to_uppercase()),
            provincia: opt_str(p, "provincia").map(|s| s.to_uppercase()),
            distrito: opt_str(p, "distrito").map(|s| s.to_uppercase()),
            eps_id: parse_opt_i64(opt_str(p, "eps_id"), "eps_id")?,
            tipo_asunto: parse_opt_i32(opt_str(p, "tipo_asunto"), "tipo_asunto")?,
            materia: opt_str(p, "materia").map(|s| s.to_uppercase()),
            q: opt_str(p, "q").map(|s| s.to_uppercase()),
            consolidar_sedapal: parse_bool_default(opt_str(p, "consolidar_sedapal"), false),
        })
    }

    fn push_where(&self, qb: &mut QueryBuilder<'_, Postgres>) {
        qb.push(" e.ind_ent_sal = '1' ");
        if let Some(d) = self.desde {
            qb.push(" AND e.fec_ing >= ")
                .push_bind(d.and_time(NaiveTime::MIN).and_utc());
        }
        if let Some(h) = self.hasta {
            qb.push(" AND e.fec_ing <= ")
                .push_bind(h.and_hms_opt(23, 59, 59).unwrap().and_utc());
        }
        if let Some(ref dpt) = self.departamento {
            qb.push(" AND UPPER(COALESCE(u.des_dpt, '')) = ")
                .push_bind(dpt.clone());
        }
        if let Some(ref prv) = self.provincia {
            qb.push(" AND UPPER(COALESCE(u.des_prv, '')) = ")
                .push_bind(prv.clone());
        }
        if let Some(ref dst) = self.distrito {
            qb.push(" AND (UPPER(COALESCE(u.des_dst, '')) = ")
                .push_bind(dst.clone())
                .push(" OR e.cod_ubi = ")
                .push_bind(dst.clone())
                .push(")");
        }
        if let Some(eps_id) = self.eps_id {
            if self.consolidar_sedapal {
                qb.push(" AND p.grupo_matriz = (SELECT grupo_matriz FROM trass_trasseps WHERE ide_prc = ")
                    .push_bind(eps_id)
                    .push(")");
            } else {
                qb.push(" AND e.eps_id = ").push_bind(eps_id);
            }
        }
        if let Some(tip) = self.tipo_asunto {
            qb.push(" AND e.tipo_asunto_id = ").push_bind(tip);
        }
        if let Some(ref mat) = self.materia {
            qb.push(" AND (UPPER(COALESCE(m.ide_mat_rec, '')) = ")
                .push_bind(mat.clone())
                .push(" OR UPPER(COALESCE(m.des_mat_rec, '')) LIKE ")
                .push_bind(format!("%{mat}%"))
                .push(")");
        }
        if let Some(ref q) = self.q {
            let pat = format!("%{q}%");
            qb.push(" AND (UPPER(e.num_exp) LIKE ")
                .push_bind(pat.clone())
                .push(" OR UPPER(e.cod_sum) LIKE ")
                .push_bind(pat.clone())
                .push(" OR UPPER(COALESCE(s.dir_sum, '')) LIKE ")
                .push_bind(pat)
                .push(")");
        }
    }
}

const EXP_JOINS: &str = "
    FROM trass_trassexpediente e
    LEFT JOIN trass_trasssuministro s ON s.ide_sum = e.suministro_id
    LEFT JOIN trass_trassubigeo u ON u.ide_ubi = s.ubigeo_id
    LEFT JOIN trass_trasseps p ON p.ide_prc = e.eps_id
    LEFT JOIN trass_trassmateriareclamo m ON m.ide_mat_rec = e.materia_id
    LEFT JOIN trass_trasstipoasunto ta ON ta.ide_tip_asu = e.tipo_asunto_id
";

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let mut kpi_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(DISTINCT e.ide_exp)::bigint AS total_exp,
                COUNT(DISTINCT NULLIF(e.cod_sum, ''))::bigint AS sum_unicos,
                COUNT(DISTINCT CASE WHEN e.cod_ubi <> '' THEN e.ide_exp END)::bigint AS con_ubi ",
    );
    kpi_qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut kpi_qb);

    let kpi_row = match kpi_qb.build().fetch_one(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let total_exp: i64 = kpi_row.try_get("total_exp").unwrap_or(0);
    let sum_unicos: i64 = kpi_row.try_get("sum_unicos").unwrap_or(0);
    let con_ubi: i64 = kpi_row.try_get("con_ubi").unwrap_or(0);

    // Variación vs periodo anterior si se enviaron desde y hasta
    let mut variacion_pct: Option<f64> = None;
    if let (Some(d), Some(h)) = (filter.desde, filter.hasta) {
        let span_days = (h - d).num_days().max(1);
        let prev_filter = FocosFilter {
            desde: Some(d - chrono::Duration::days(span_days + 1)),
            hasta: Some(d - chrono::Duration::days(1)),
            departamento: filter.departamento.clone(),
            provincia: filter.provincia.clone(),
            distrito: filter.distrito.clone(),
            eps_id: filter.eps_id,
            tipo_asunto: filter.tipo_asunto,
            materia: filter.materia.clone(),
            q: filter.q.clone(),
            consolidar_sedapal: filter.consolidar_sedapal,
        };
        let mut prev_qb = QueryBuilder::<Postgres>::new("SELECT COUNT(DISTINCT e.ide_exp)::bigint ");
        prev_qb.push(EXP_JOINS).push(" WHERE ");
        prev_filter.push_where(&mut prev_qb);
        let prev_total: i64 = prev_qb
            .build_query_scalar()
            .fetch_one(&state.pool)
            .await
            .unwrap_or(0);
        if prev_total > 0 {
            variacion_pct = Some(round2(((total_exp - prev_total) as f64 / prev_total as f64) * 100.0));
        }
    }

    // Materia #1
    let mut mat_qb = QueryBuilder::<Postgres>::new(
        "SELECT COALESCE(m.des_mat_rec, 'SIN MATERIA') AS materia, COUNT(DISTINCT e.ide_exp)::bigint AS cnt ",
    );
    mat_qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut mat_qb);
    mat_qb.push(" GROUP BY 1 ORDER BY cnt DESC LIMIT 1");
    let mat_top = mat_qb.build().fetch_optional(&state.pool).await.ok().flatten();
    let (mat_top_name, mat_top_cnt) = mat_top
        .map(|r| {
            (
                r.try_get::<String, _>("materia").unwrap_or_default(),
                r.try_get::<i64, _>("cnt").unwrap_or(0),
            )
        })
        .unwrap_or_else(|| ("SIN DATO".to_string(), 0));

    // Top 15 distritos apilados por materia
    let mut top_qb = QueryBuilder::<Postgres>::new(
        "SELECT e.cod_ubi, COALESCE(MAX(u.des_dst), e.cod_ubi) AS distrito,
                COALESCE(MAX(u.des_dpt), '') AS departamento,
                COALESCE(m.des_mat_rec, 'SIN MATERIA') AS materia,
                COUNT(DISTINCT e.ide_exp)::bigint AS cnt ",
    );
    top_qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut top_qb);
    top_qb.push(" AND e.cod_ubi <> '' GROUP BY e.cod_ubi, m.des_mat_rec ORDER BY cnt DESC LIMIT 120");
    let top_rows = top_qb.build().fetch_all(&state.pool).await.unwrap_or_default();
    let mut by_dst: HashMap<String, (String, String, i64, serde_json::Map<String, Value>)> =
        HashMap::new();
    for r in top_rows {
        let cu: String = r.try_get("cod_ubi").unwrap_or_default();
        let dst: String = r.try_get("distrito").unwrap_or_default();
        let dpt: String = r.try_get("departamento").unwrap_or_default();
        let mat: String = r.try_get("materia").unwrap_or_default();
        let cnt: i64 = r.try_get("cnt").unwrap_or(0);
        let entry = by_dst
            .entry(cu)
            .or_insert_with(|| (dst, dpt, 0, serde_json::Map::new()));
        entry.2 += cnt;
        entry.3.insert(mat, json!(cnt));
    }
    let mut top_distritos: Vec<Value> = by_dst
        .into_iter()
        .map(|(cu, (dst, dpt, tot, mats))| {
            json!({
                "cod_ubi": cu,
                "distrito": dst,
                "departamento": dpt,
                "total": tot,
                "por_materia": mats
            })
        })
        .collect();
    top_distritos.sort_by(|a, b| b["total"].as_i64().cmp(&a["total"].as_i64()));
    top_distritos.truncate(15);

    // Radar de alertas tempranas: usa la última semana ISO COMPLETA dentro del filtro `hasta`
    // (excluye semanas en curso incompletas donde fecha_inicio_semana + 6 días > CURRENT_DATE)
    let mut lw_qb = QueryBuilder::<Postgres>::new(
        "SELECT semana_iso
         FROM trass_trassfocosemanaldistrito
         WHERE (fecha_inicio_semana + INTERVAL '6 days')::date <= CURRENT_DATE ",
    );
    if let Some(h) = filter.hasta {
        lw_qb
            .push(" AND (fecha_inicio_semana + INTERVAL '6 days')::date <= ")
            .push_bind(h);
    }
    lw_qb.push(" ORDER BY fecha_inicio_semana DESC LIMIT 1");
    let mut latest_week: Option<String> = lw_qb
        .build_query_scalar()
        .fetch_optional(&state.pool)
        .await
        .ok()
        .flatten();
    if latest_week.is_none() {
        latest_week = sqlx::query_scalar(
            "SELECT MAX(semana_iso) FROM trass_trassfocosemanaldistrito",
        )
        .fetch_optional(&state.pool)
        .await
        .ok()
        .flatten();
    }

    let mut alertas_activas: i64 = 0;
    let mut radar_alertas: Vec<Value> = Vec::new();
    if let Some(ref lw) = latest_week {
        alertas_activas = sqlx::query_scalar(
            "SELECT COUNT(*)::bigint
             FROM trass_trassfocosemanaldistrito
             WHERE semana_iso = $1 AND es_alerta = true",
        )
        .bind(lw)
        .fetch_one(&state.pool)
        .await
        .unwrap_or(0);

        let alert_rows = sqlx::query(
            "SELECT f.cod_ubi, COALESCE(u.des_dst, f.cod_ubi) AS distrito,
                    COALESCE(u.des_dpt, '') AS departamento,
                    f.semana_iso, f.expedientes, f.suministros_unicos,
                    f.media_12sem, f.std_12sem, f.z_score, f.es_alerta,
                    f.materia_dominante, f.eps_principal
             FROM trass_trassfocosemanaldistrito f
             LEFT JOIN (SELECT DISTINCT ON (cod_ubi) cod_ubi, des_dst, des_dpt FROM trass_trassubigeo) u
               ON u.cod_ubi = f.cod_ubi
             WHERE f.semana_iso = $1
             ORDER BY f.es_alerta DESC, f.z_score DESC NULLS LAST, f.expedientes DESC
             LIMIT 20",
        )
        .bind(lw)
        .fetch_all(&state.pool)
        .await
        .unwrap_or_default();

        for r in alert_rows {
            let cu: String = r.try_get("cod_ubi").unwrap_or_default();
            let spark: Vec<i32> = sqlx::query_scalar(
                "SELECT expedientes FROM (
                    SELECT expedientes, fecha_inicio_semana
                    FROM trass_trassfocosemanaldistrito
                    WHERE cod_ubi = $1
                    ORDER BY fecha_inicio_semana DESC
                    LIMIT 12
                ) t ORDER BY fecha_inicio_semana ASC",
            )
            .bind(&cu)
            .fetch_all(&state.pool)
            .await
            .unwrap_or_default();

            radar_alertas.push(json!({
                "cod_ubi": cu,
                "distrito": r.try_get::<String, _>("distrito").unwrap_or_default(),
                "departamento": r.try_get::<String, _>("departamento").unwrap_or_default(),
                "semana_iso": r.try_get::<String, _>("semana_iso").unwrap_or_default(),
                "expedientes": r.try_get::<i32, _>("expedientes").unwrap_or(0),
                "suministros_unicos": r.try_get::<i32, _>("suministros_unicos").unwrap_or(0),
                "media_12sem": r.try_get::<f64, _>("media_12sem").unwrap_or(0.0),
                "std_12sem": r.try_get::<f64, _>("std_12sem").unwrap_or(0.0),
                "z_score": r.try_get::<Option<f64>, _>("z_score").ok().flatten(),
                "es_alerta": r.try_get::<bool, _>("es_alerta").unwrap_or(false),
                "materia_dominante": r.try_get::<String, _>("materia_dominante").unwrap_or_default(),
                "eps_principal": r.try_get::<String, _>("eps_principal").unwrap_or_default(),
                "sparkline_12sem": spark
            }));
        }
    }

    let semaforo = if alertas_activas == 0 {
        "verde"
    } else if alertas_activas <= 5 {
        "ambar"
    } else {
        "rojo"
    };

    let payload = json!({
        "api_version": API_VERSION,
        "kpis": {
            "total_expedientes": total_exp,
            "variacion_pct": variacion_pct,
            "suministros_unicos": sum_unicos,
            "ratio_exp_suministro": if sum_unicos > 0 { round2(total_exp as f64 / sum_unicos as f64) } else { 0.0 },
            "distritos_alerta_z2": alertas_activas,
            "semaforo_alerta": semaforo,
            "cobertura_geografica_pct": pct(con_ubi as f64, total_exp as f64),
            "materia_principal": {
                "nombre": mat_top_name,
                "expedientes": mat_top_cnt,
                "participacion_pct": pct(mat_top_cnt as f64, total_exp as f64)
            }
        },
        "ultima_semana": latest_week,
        "top_15_distritos": top_distritos,
        "radar_alertas": radar_alertas
    });
    json_response(&headers, &payload)
}

pub async fn get_mapa_geojson(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let nivel = opt_str(&params, "nivel").unwrap_or("DISTRICT").to_uppercase();
    let (code_expr, admin_level, tol) = match nivel.as_str() {
        "DEPARTMENT" => ("LEFT(e.cod_ubi, 2)", "DEPARTMENT", 0.01_f64),
        "PROVINCE" => ("LEFT(e.cod_ubi, 4)", "PROVINCE", 0.005_f64),
        "DISTRICT" => ("e.cod_ubi", "DISTRICT", 0.002_f64),
        _ => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "nivel debe ser DEPARTMENT, PROVINCE o DISTRICT.",
            )
        }
    };

    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "WITH agg AS (
            SELECT {code_expr} AS code,
                   COUNT(DISTINCT e.ide_exp)::bigint AS total_expedientes,
                   COUNT(DISTINCT NULLIF(e.cod_sum, ''))::bigint AS suministros_unicos,
                   MAX(u.des_dpt) AS departamento,
                   MAX(u.des_prv) AS provincia,
                   MAX(u.des_dst) AS distrito,
                   MODE() WITHIN GROUP (ORDER BY m.des_mat_rec) AS materia_dominante,
                   MODE() WITHIN GROUP (ORDER BY p.des_nom_rzn) AS eps_principal
            {EXP_JOINS}
            WHERE "
    ));
    filter.push_where(&mut qb);
    qb.push(format!(
        " AND e.cod_ubi <> ''
            GROUP BY 1
        )
        SELECT a.code, a.total_expedientes, a.suministros_unicos,
               a.departamento, a.provincia, a.distrito,
               a.materia_dominante, a.eps_principal,
               f.z_score, COALESCE(f.es_alerta, false) AS es_alerta,
               CASE WHEN au.geometry IS NOT NULL
                    THEN ST_AsGeoJSON(ST_SimplifyPreserveTopology(au.geometry, {tol}), 5)
                    ELSE NULL END AS geojson
        FROM agg a
        LEFT JOIN core_administrativeunit au ON au.level = '{admin_level}' AND au.code = a.code
        LEFT JOIN LATERAL (
            SELECT z_score, es_alerta FROM trass_trassfocosemanaldistrito ff
            WHERE ff.cod_ubi = a.code
            ORDER BY ff.fecha_inicio_semana DESC LIMIT 1
        ) f ON true
        ORDER BY a.total_expedientes DESC"
    ));

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let mut geometry_available = false;
    let features: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let geom_str: Option<String> = r.try_get("geojson").ok().flatten();
            let geometry = geom_str
                .and_then(|s| serde_json::from_str::<Value>(&s).ok())
                .unwrap_or(Value::Null);
            if !geometry.is_null() {
                geometry_available = true;
            }
            json!({
                "type": "Feature",
                "id": r.try_get::<String, _>("code").unwrap_or_default(),
                "geometry": geometry,
                "properties": {
                    "code": r.try_get::<String, _>("code").unwrap_or_default(),
                    "nivel": nivel,
                    "departamento": r.try_get::<Option<String>, _>("departamento").ok().flatten(),
                    "provincia": if nivel == "DEPARTMENT" { None } else { r.try_get::<Option<String>, _>("provincia").ok().flatten() },
                    "distrito": if nivel == "DISTRICT" { r.try_get::<Option<String>, _>("distrito").ok().flatten() } else { None },
                    "total_expedientes": r.try_get::<i64, _>("total_expedientes").unwrap_or(0),
                    "suministros_unicos": r.try_get::<i64, _>("suministros_unicos").unwrap_or(0),
                    "z_score": r.try_get::<Option<f64>, _>("z_score").ok().flatten(),
                    "es_alerta": r.try_get::<bool, _>("es_alerta").unwrap_or(false),
                    "materia_dominante": r.try_get::<Option<String>, _>("materia_dominante").ok().flatten(),
                    "eps_principal": r.try_get::<Option<String>, _>("eps_principal").ok().flatten()
                }
            })
        })
        .collect();

    let payload = json!({
        "type": "FeatureCollection",
        "nivel": nivel,
        "geometry_available": geometry_available,
        "total": features.len(),
        "features": features,
        "api_version": API_VERSION
    });
    geojson_response(&headers, &payload)
}

pub async fn get_microzonas_geojson(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (limit, _) = match parse_pagination(&params, 1000, 5000) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let ubigeo = opt_str(&params, "ubigeo");

    let mut qb = QueryBuilder::<Postgres>::new(
        "SELECT e.ide_exp, e.num_exp, e.cod_sum, COALESCE(s.dir_sum, '') AS dir_sum,
                e.cod_ubi, COALESCE(p.des_nom_rzn, '') AS eps,
                COALESCE(m.des_mat_rec, '') AS materia,
                ST_X(s.geom) AS lon, ST_Y(s.geom) AS lat ",
    );
    qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut qb);
    qb.push(" AND s.geom IS NOT NULL ");
    if let Some(u) = ubigeo {
        qb.push(" AND e.cod_ubi = ").push_bind(u);
    }
    qb.push(" ORDER BY e.fec_ing DESC LIMIT ").push_bind(limit);

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let features: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let lon: f64 = r.try_get("lon").unwrap_or(0.0);
            let lat: f64 = r.try_get("lat").unwrap_or(0.0);
            json!({
                "type": "Feature",
                "id": r.try_get::<i64, _>("ide_exp").unwrap_or(0),
                "geometry": { "type": "Point", "coordinates": [lon, lat] },
                "properties": {
                    "num_exp": r.try_get::<String, _>("num_exp").unwrap_or_default(),
                    "cod_sum": r.try_get::<String, _>("cod_sum").unwrap_or_default(),
                    "dir_sum": r.try_get::<String, _>("dir_sum").unwrap_or_default(),
                    "cod_ubi": r.try_get::<String, _>("cod_ubi").unwrap_or_default(),
                    "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                    "materia": r.try_get::<String, _>("materia").unwrap_or_default()
                }
            })
        })
        .collect();

    let cov_row = sqlx::query(
        "SELECT COUNT(*)::bigint AS total, COUNT(geom)::bigint AS geocoded
         FROM trass_trasssuministro",
    )
    .fetch_optional(&state.pool)
    .await
    .ok()
    .flatten();
    let (tot_s, geo_s) = cov_row
        .map(|r| {
            (
                r.try_get::<i64, _>("total").unwrap_or(0),
                r.try_get::<i64, _>("geocoded").unwrap_or(0),
            )
        })
        .unwrap_or((0, 0));

    geojson_response(
        &headers,
        &json!({
            "type": "FeatureCollection",
            "total": features.len(),
            "geocoding_coverage_pct": pct(geo_s as f64, tot_s as f64),
            "features": features,
            "api_version": API_VERSION
        }),
    )
}

pub async fn get_serie_temporal(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let gran = opt_str(&params, "granularidad").unwrap_or("semanal").to_lowercase();
    let trunc_expr = match gran.as_str() {
        "semanal" => "e.semana_iso",
        "mensual" => "TO_CHAR(e.fec_ing, 'YYYY-MM')",
        _ => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "granularidad debe ser semanal o mensual.",
            )
        }
    };

    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT {trunc_expr} AS periodo, COUNT(DISTINCT e.ide_exp)::bigint AS valor "
    ));
    qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut qb);
    qb.push(" GROUP BY 1 ORDER BY 1 ASC");

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let mut hist: Vec<f64> = Vec::new();
    let mut series: Vec<Value> = Vec::with_capacity(rows.len());
    for r in rows {
        let periodo: String = r.try_get("periodo").unwrap_or_default();
        let val = r.try_get::<i64, _>("valor").unwrap_or(0) as f64;
        let window_start = hist.len().saturating_sub(12);
        let win = &hist[window_start..];
        let (mean, std, z_score) = if win.is_empty() {
            (0.0, 0.0, Value::Null)
        } else {
            let m = win.iter().sum::<f64>() / win.len() as f64;
            let var = win.iter().map(|x| (x - m).powi(2)).sum::<f64>() / win.len() as f64;
            let s = var.sqrt();
            let z = if s > 1e-9 {
                json!(round2((val - m) / s))
            } else {
                Value::Null
            };
            (round2(m), round2(s), z)
        };
        series.push(json!({
            "periodo": periodo,
            "valor": val as i64,
            "media_12": mean,
            "banda_inf": round2((mean - 2.0 * std).max(0.0)),
            "banda_sup": round2(mean + 2.0 * std),
            "z_score": z_score
        }));
        hist.push(val);
    }

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "granularidad": gran,
            "series": series
        }),
    )
}

async fn query_expedientes(
    pool: &sqlx::PgPool,
    filter: &FocosFilter,
    limit: i64,
    offset: i64,
) -> Result<(i64, Vec<sqlx::postgres::PgRow>), sqlx::Error> {
    let mut count_qb = QueryBuilder::<Postgres>::new("SELECT COUNT(DISTINCT e.ide_exp)::bigint ");
    count_qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut count_qb);
    let total: i64 = count_qb.build_query_scalar().fetch_one(pool).await?;

    let mut data_qb = QueryBuilder::<Postgres>::new(
        "SELECT e.ide_exp, e.num_exp, e.fec_ing::date::text AS fec_ing, e.cod_sum,
                COALESCE(s.dir_sum, '') AS dir_sum,
                COALESCE(p.des_nom_rzn, '') AS eps,
                COALESCE(m.des_mat_rec, '') AS des_mat_rec,
                COALESCE(ta.des_tip_asu, '') AS des_tip_asu,
                COALESCE(u.des_dpt, '') AS departamento,
                COALESCE(u.des_dst, '') AS distrito,
                e.cod_ubi ",
    );
    data_qb.push(EXP_JOINS).push(" WHERE ");
    filter.push_where(&mut data_qb);
    data_qb
        .push(" ORDER BY e.fec_ing DESC, e.ide_exp DESC LIMIT ")
        .push_bind(limit)
        .push(" OFFSET ")
        .push_bind(offset);
    let rows = data_qb.build().fetch_all(pool).await?;
    Ok((total, rows))
}

pub async fn get_expedientes(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (limit, offset) = match parse_pagination(&params, 50, 200) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };

    let (total, rows) = match query_expedientes(&state.pool, &filter, limit, offset).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };
    let items: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "ide_exp": r.try_get::<i64, _>("ide_exp").unwrap_or(0),
                "num_exp": r.try_get::<String, _>("num_exp").unwrap_or_default(),
                "fec_ing": r.try_get::<String, _>("fec_ing").unwrap_or_default(),
                "cod_sum": r.try_get::<String, _>("cod_sum").unwrap_or_default(),
                "dir_sum": r.try_get::<String, _>("dir_sum").unwrap_or_default(),
                "eps": r.try_get::<String, _>("eps").unwrap_or_default(),
                "des_mat_rec": r.try_get::<String, _>("des_mat_rec").unwrap_or_default(),
                "des_tip_asu": r.try_get::<String, _>("des_tip_asu").unwrap_or_default(),
                "departamento": r.try_get::<String, _>("departamento").unwrap_or_default(),
                "distrito": r.try_get::<String, _>("distrito").unwrap_or_default(),
                "cod_ubi": r.try_get::<String, _>("cod_ubi").unwrap_or_default()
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

pub async fn export_expedientes_csv(
    State(state): State<AppState>,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match FocosFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (_, rows) = match query_expedientes(&state.pool, &filter, MAX_EXPORT_ROWS, 0).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };
    let out: Vec<Vec<String>> = rows
        .into_iter()
        .map(|r| {
            vec![
                r.try_get::<String, _>("num_exp").unwrap_or_default(),
                r.try_get::<String, _>("fec_ing").unwrap_or_default(),
                r.try_get::<String, _>("cod_sum").unwrap_or_default(),
                r.try_get::<String, _>("dir_sum").unwrap_or_default(),
                r.try_get::<String, _>("eps").unwrap_or_default(),
                r.try_get::<String, _>("des_mat_rec").unwrap_or_default(),
                r.try_get::<String, _>("des_tip_asu").unwrap_or_default(),
                r.try_get::<String, _>("departamento").unwrap_or_default(),
                r.try_get::<String, _>("distrito").unwrap_or_default(),
                r.try_get::<String, _>("cod_ubi").unwrap_or_default(),
            ]
        })
        .collect();

    csv_response(
        "trass_focos_expedientes.csv",
        &[
            "NUM_EXP", "FEC_ING", "COD_SUM", "DIR_SUM", "EPS", "MATERIA",
            "TIPO_ASUNTO", "DEPARTAMENTO", "DISTRITO", "COD_UBI",
        ],
        &out,
    )
}
