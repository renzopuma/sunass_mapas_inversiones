use crate::common::{
    classify_mef_quadrant, csv_response, db_err, fuente_poblacion_censo_2017, geojson_response,
    json_error, json_response, opt_str, parse_opt_i32, parse_pagination, pct, quartiles, round2,
    API_VERSION, AppState, MAX_EXPORT_ROWS,
};
use axum::{
    extract::{Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

struct MefFilter {
    anio_desde: i16,
    anio_hasta: i16,
    nivel_gobierno: Option<String>, // E, R, M
    tipo_gasto: String,             // 2 (proyecto), 3 (actividad), all
    departamento: Option<String>,
    tipo_reclamo: String,           // operacional, comercial, todos
}

impl MefFilter {
    fn from_params(p: &HashMap<String, String>) -> Result<Self, String> {
        let anio_desde = parse_opt_i32(opt_str(p, "anio_desde"), "anio_desde")?.unwrap_or(2024) as i16;
        let anio_hasta = parse_opt_i32(opt_str(p, "anio_hasta"), "anio_hasta")?.unwrap_or(2026) as i16;
        let nivel_gobierno = match opt_str(p, "nivel_gobierno").map(|s| s.to_uppercase()).as_deref() {
            None | Some("ALL") | Some("TODOS") => None,
            Some("E") | Some("NACIONAL") => Some("E".to_string()),
            Some("R") | Some("REGIONAL") => Some("R".to_string()),
            Some("M") | Some("LOCAL") => Some("M".to_string()),
            Some(other) => {
                return Err(format!(
                    "nivel_gobierno inválido: '{other}'. Use E, R, M o ALL."
                ))
            }
        };
        let tipo_gasto = match opt_str(p, "tipo_gasto").map(|s| s.to_lowercase()).as_deref() {
            None | Some("proyecto") | Some("2") => "2".to_string(),
            Some("actividad") | Some("3") => "3".to_string(),
            Some("todos") | Some("all") => "all".to_string(),
            Some(other) => {
                return Err(format!(
                    "tipo_gasto inválido: '{other}'. Use proyecto, actividad o todos."
                ))
            }
        };
        let tipo_reclamo = match opt_str(p, "tipo_reclamo").map(|s| s.to_lowercase()).as_deref() {
            None | Some("todos") | Some("all") => "todos".to_string(),
            Some("operacional") => "operacional".to_string(),
            Some("comercial") => "comercial".to_string(),
            Some(other) => {
                return Err(format!(
                    "tipo_reclamo inválido: '{other}'. Use operacional, comercial o todos."
                ))
            }
        };
        Ok(Self {
            anio_desde,
            anio_hasta,
            nivel_gobierno,
            tipo_gasto,
            departamento: opt_str(p, "departamento").map(|s| s.to_uppercase()),
            tipo_reclamo,
        })
    }

    fn push_mef_where(&self, qb: &mut QueryBuilder<'_, Postgres>) {
        qb.push(" m.ano_eje >= ")
            .push_bind(self.anio_desde)
            .push(" AND m.ano_eje <= ")
            .push_bind(self.anio_hasta);
        if let Some(ref ng) = self.nivel_gobierno {
            qb.push(" AND m.nivel_gobierno = ").push_bind(ng.clone());
        }
        if self.tipo_gasto != "all" {
            qb.push(" AND m.tipo_act_proy = ")
                .push_bind(self.tipo_gasto.clone());
        }
        if let Some(ref dpt) = self.departamento {
            qb.push(" AND (UPPER(m.departamento_meta_nombre) = ")
                .push_bind(dpt.clone())
                .push(" OR m.departamento_meta = ")
                .push_bind(dpt.clone())
                .push(")");
        }
    }
}

struct TerritoryRow {
    code: String,
    departamento: String,
    provincia: String,
    distrito: String,
    pia: f64,
    pim: f64,
    devengado: f64,
    num_proyectos: i64,
    reclamos: i64,
    poblacion: i64,
    ejecucion_pct: f64,
    dev_per_capita: Option<f64>,
    tasa_reclamos_10k: Option<f64>,
    cuadrante: &'static str,
}

/// Cruza inversión pública MEF (Función 18: Saneamiento) con conflictividad TRASS
/// y población oficial del Censo Nacional INEI 2017 (`core_territorialindicator.poblacion`).
/// Nota: los indicadores per cápita y tasas por 10,000 hab. usan población oficial CPV 2017.
async fn load_territory_matrix(
    pool: &sqlx::PgPool,
    filter: &MefFilter,
    by_department: bool,
) -> Result<Vec<TerritoryRow>, sqlx::Error> {
    let (mef_key, mef_dpt, trass_key, admin_level) = if by_department {
        ("m.departamento_meta", "MAX(m.departamento_meta_nombre)", "LEFT(e.cod_ubi, 2)", "DEPARTMENT")
    } else {
        ("m.cod_ubi", "MAX(m.departamento_ejecutora_nombre)", "e.cod_ubi", "DISTRICT")
    };

    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "WITH mef AS (
            SELECT {mef_key} AS code,
                   {mef_dpt} AS departamento,
                   MAX(m.provincia_ejecutora_nombre) AS provincia,
                   MAX(m.distrito_ejecutora_nombre) AS distrito,
                   COALESCE(SUM(m.pia), 0)::float8 AS pia,
                   COALESCE(SUM(m.pim), 0)::float8 AS pim,
                   COALESCE(SUM(m.devengado), 0)::float8 AS devengado,
                   COALESCE(SUM(m.num_proyectos), 0)::bigint AS num_proyectos
            FROM trass_mefsaneamientodistritalanual m
            WHERE "
    ));
    filter.push_mef_where(&mut qb);
    qb.push(format!(
        " GROUP BY 1
        ), rec AS (
            SELECT {trass_key} AS code,
                   COUNT(DISTINCT e.ide_exp)::bigint AS reclamos
            FROM trass_trassexpediente e
            LEFT JOIN trass_trassmateriareclamo mat ON mat.ide_mat_rec = e.materia_id
            WHERE e.ind_ent_sal = '1' AND e.cod_ubi <> ''
              AND e.anio_ing >= "
    ))
    .push_bind(filter.anio_desde)
    .push(" AND e.anio_ing <= ")
    .push_bind(filter.anio_hasta);
    if filter.tipo_reclamo == "operacional" {
        qb.push(" AND mat.categoria_prop6 = 'OPERACIONAL' ");
    } else if filter.tipo_reclamo == "comercial" {
        qb.push(" AND mat.categoria_prop6 = 'COMERCIAL' ");
    }
    qb.push(format!(
        " GROUP BY 1
        )
        SELECT mef.code, mef.departamento, mef.provincia, mef.distrito,
               mef.pia, mef.pim, mef.devengado, mef.num_proyectos,
               COALESCE(rec.reclamos, 0)::bigint AS reclamos,
               COALESCE(ti.poblacion, 0)::bigint AS poblacion
        FROM mef
        LEFT JOIN rec ON rec.code = mef.code
        LEFT JOIN core_territorialindicator ti ON ti.level = '{admin_level}' AND ti.code = mef.code
        ORDER BY mef.pim DESC"
    ));

    let rows = qb.build().fetch_all(pool).await?;
    let mut out: Vec<TerritoryRow> = Vec::with_capacity(rows.len());
    let mut dev_pc_vals: Vec<f64> = Vec::new();
    let mut rec_10k_vals: Vec<f64> = Vec::new();

    for r in rows {
        let pia: f64 = r.try_get("pia").unwrap_or(0.0);
        let pim: f64 = r.try_get("pim").unwrap_or(0.0);
        let dev: f64 = r.try_get("devengado").unwrap_or(0.0);
        let reclamos: i64 = r.try_get("reclamos").unwrap_or(0);
        let pob: i64 = r.try_get("poblacion").unwrap_or(0);
        let dev_pc = if pob > 0 {
            let v = round2(dev / pob as f64);
            dev_pc_vals.push(v);
            Some(v)
        } else {
            None
        };
        let t10k = if pob > 0 {
            let v = round2((reclamos as f64 / pob as f64) * 10_000.0);
            rec_10k_vals.push(v);
            Some(v)
        } else {
            None
        };
        out.push(TerritoryRow {
            code: r.try_get("code").unwrap_or_default(),
            departamento: r.try_get("departamento").unwrap_or_default(),
            provincia: r.try_get("provincia").unwrap_or_default(),
            distrito: r.try_get("distrito").unwrap_or_default(),
            pia: round2(pia),
            pim: round2(pim),
            devengado: round2(dev),
            num_proyectos: r.try_get("num_proyectos").unwrap_or(0),
            reclamos,
            poblacion: pob,
            ejecucion_pct: pct(dev, pim),
            dev_per_capita: dev_pc,
            tasa_reclamos_10k: t10k,
            cuadrante: "BAJA_PRIORIDAD",
        });
    }

    // Fallback to raw reclamos / raw devengado when census population is empty
    let use_raw = dev_pc_vals.is_empty();
    let (q25_d, _, q75_d) = if use_raw {
        let vals: Vec<f64> = out.iter().map(|t| t.devengado).collect();
        quartiles(&vals)
    } else {
        quartiles(&dev_pc_vals)
    };
    let (_, _, q75_r) = if use_raw {
        let vals: Vec<f64> = out.iter().map(|t| t.reclamos as f64).collect();
        quartiles(&vals)
    } else {
        quartiles(&rec_10k_vals)
    };

    for t in &mut out {
        let d_metric = if use_raw {
            t.devengado
        } else {
            t.dev_per_capita.unwrap_or(0.0)
        };
        let r_metric = if use_raw {
            t.reclamos as f64
        } else {
            t.tasa_reclamos_10k.unwrap_or(0.0)
        };
        t.cuadrante = classify_mef_quadrant(d_metric, r_metric, q75_r, q25_d, q75_d);
    }

    Ok(out)
}

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match MefFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let by_dept = opt_str(&params, "nivel").map(|s| s.eq_ignore_ascii_case("DEPARTMENT")).unwrap_or(false);
    let rows = match load_territory_matrix(&state.pool, &filter, by_dept).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };

    if rows.is_empty() {
        return json_response(
            &headers,
            &json!({
                "api_version": API_VERSION,
                "available": false,
                "mensaje": "No hay datos MEF cargados para los filtros indicados.",
                "kpis": {},
                "cuadrantes": []
            }),
        );
    }

    let tot_pia: f64 = rows.iter().map(|r| r.pia).sum();
    let tot_pim: f64 = rows.iter().map(|r| r.pim).sum();
    let tot_dev: f64 = rows.iter().map(|r| r.devengado).sum();
    let tot_pob: i64 = rows.iter().map(|r| r.poblacion).sum();
    let desatendidos = rows
        .iter()
        .filter(|r| r.cuadrante == "ZONA_DESATENDIDA" || (r.reclamos > 0 && r.ejecucion_pct < 60.0))
        .count();
    let ineficaces = rows
        .iter()
        .filter(|r| r.cuadrante == "INVERSION_INEFICAZ")
        .count();

    let cuadrantes: Vec<Value> = rows
        .iter()
        .take(500)
        .map(|r| {
            json!({
                "code": r.code,
                "departamento": r.departamento,
                "distrito": if by_dept { r.departamento.clone() } else { r.distrito.clone() },
                "pim": r.pim,
                "devengado": r.devengado,
                "ejecucion_pct": r.ejecucion_pct,
                "devengado_per_capita": r.dev_per_capita,
                "reclamos": r.reclamos,
                "tasa_reclamos_10k": r.tasa_reclamos_10k,
                "poblacion": r.poblacion,
                "cuadrante": r.cuadrante
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "available": true,
            "fuente_poblacion": fuente_poblacion_censo_2017(),
            "filtros": {
                "anio_desde": filter.anio_desde,
                "anio_hasta": filter.anio_hasta,
                "nivel_gobierno": filter.nivel_gobierno,
                "tipo_gasto": filter.tipo_gasto,
                "tipo_reclamo": filter.tipo_reclamo
            },
            "kpis": {
                "pia_total": round2(tot_pia),
                "pim_total": round2(tot_pim),
                "devengado_total": round2(tot_dev),
                "ejecucion_pct": pct(tot_dev, tot_pim),
                "devengado_per_capita_nacional": if tot_pob > 0 { Some(round2(tot_dev / tot_pob as f64)) } else { None },
                "territorios_evaluados": rows.len(),
                "distritos_alta_conflictividad_baja_ejecucion": desatendidos,
                "distritos_alta_inversion_conflictividad_persistente": ineficaces
            },
            "cuadrantes": cuadrantes
        }),
    )
}

pub async fn get_mapa_geojson(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match MefFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let nivel = opt_str(&params, "nivel").unwrap_or("DISTRICT").to_uppercase();
    let by_dept = match nivel.as_str() {
        "DEPARTMENT" => true,
        "DISTRICT" => false,
        _ => return json_error(StatusCode::BAD_REQUEST, "nivel debe ser DISTRICT o DEPARTMENT."),
    };
    let rows = match load_territory_matrix(&state.pool, &filter, by_dept).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };
    let admin_level = if by_dept { "DEPARTMENT" } else { "DISTRICT" };
    let tol = if by_dept { 0.01_f64 } else { 0.002_f64 };
    let geom_rows = sqlx::query(&format!(
        "SELECT code, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geometry, {tol}), 5) AS geojson
         FROM core_administrativeunit
         WHERE level = $1 AND geometry IS NOT NULL"
    ))
    .bind(admin_level)
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let mut geom_map: HashMap<String, Value> = HashMap::new();
    for r in geom_rows {
        let code: String = r.try_get("code").unwrap_or_default();
        if let Some(s) = r.try_get::<Option<String>, _>("geojson").ok().flatten() {
            if let Ok(v) = serde_json::from_str::<Value>(&s) {
                geom_map.insert(code, v);
            }
        }
    }

    let geometry_available = !geom_map.is_empty();
    let features: Vec<Value> = rows
        .into_iter()
        .take(2000)
        .map(|t| {
            let geom = geom_map.remove(&t.code).unwrap_or(Value::Null);
            json!({
                "type": "Feature",
                "id": t.code,
                "geometry": geom,
                "properties": {
                    "code": t.code,
                    "nivel": nivel,
                    "departamento": t.departamento,
                    "distrito": t.distrito,
                    "pim": t.pim,
                    "devengado": t.devengado,
                    "ejecucion_pct": t.ejecucion_pct,
                    "devengado_per_capita": t.dev_per_capita,
                    "reclamos": t.reclamos,
                    "tasa_reclamos_10k": t.tasa_reclamos_10k,
                    "cuadrante_brecha": t.cuadrante
                }
            })
        })
        .collect();

    geojson_response(
        &headers,
        &json!({
            "type": "FeatureCollection",
            "nivel": nivel,
            "geometry_available": geometry_available,
            "fuente_poblacion": fuente_poblacion_censo_2017(),
            "total": features.len(),
            "features": features,
            "api_version": API_VERSION
        }),
    )
}

pub async fn get_evolucion(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match MefFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let cod_ubi = opt_str(&params, "cod_ubi");
    let gran = opt_str(&params, "granularidad").unwrap_or("anual").to_lowercase();
    if gran != "anual" && gran != "mensual" {
        return json_error(StatusCode::BAD_REQUEST, "granularidad debe ser anual o mensual.");
    }

    let (mef_tbl, periodo_expr, rec_periodo_expr) = if gran == "mensual" {
        (
            "trass_mefsaneamientomensual",
            "CONCAT(m.ano_eje::text, '-', LPAD(m.mes_eje::text, 2, '0'))",
            "CONCAT(e.anio_ing::text, '-', LPAD(e.mes_ing::text, 2, '0'))",
        )
    } else {
        (
            "trass_mefsaneamientodistritalanual",
            "m.ano_eje::text",
            "e.anio_ing::text",
        )
    };

    let mut mqb = QueryBuilder::<Postgres>::new(format!(
        "SELECT {periodo_expr} AS periodo,
                COALESCE(SUM(m.pim), 0)::float8 AS pim,
                COALESCE(SUM(m.devengado), 0)::float8 AS devengado
         FROM {mef_tbl} m WHERE "
    ));
    filter.push_mef_where(&mut mqb);
    if gran == "mensual" {
        mqb.push(" AND m.mes_eje > 0 ");
    }
    if let Some(u) = cod_ubi {
        mqb.push(" AND m.cod_ubi = ").push_bind(u.to_string());
    }
    mqb.push(" GROUP BY 1 ORDER BY 1");
    let mrows = match mqb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    let mut rqb = QueryBuilder::<Postgres>::new(format!(
        "SELECT {rec_periodo_expr} AS periodo,
                COUNT(*) FILTER (WHERE mat.categoria_prop6 = 'OPERACIONAL')::bigint AS operacionales,
                COUNT(*) FILTER (WHERE mat.categoria_prop6 = 'COMERCIAL')::bigint AS comerciales
         FROM trass_trassexpediente e
         LEFT JOIN trass_trassmateriareclamo mat ON mat.ide_mat_rec = e.materia_id
         LEFT JOIN (SELECT DISTINCT ON (cod_ubi) cod_ubi, des_dpt FROM trass_trassubigeo) u ON u.cod_ubi = e.cod_ubi
         WHERE e.ind_ent_sal = '1'
           AND e.anio_ing >= "
    ));
    rqb.push_bind(filter.anio_desde)
        .push(" AND e.anio_ing <= ")
        .push_bind(filter.anio_hasta);
    if let Some(u) = cod_ubi {
        rqb.push(" AND e.cod_ubi = ").push_bind(u.to_string());
    }
    if let Some(ref dpt) = filter.departamento {
        rqb.push(" AND (UPPER(COALESCE(u.des_dpt, '')) = ")
            .push_bind(dpt.clone())
            .push(" OR LEFT(e.cod_ubi, 2) = ")
            .push_bind(dpt.clone())
            .push(")");
    }
    rqb.push(" GROUP BY 1 ORDER BY 1");
    let rrows = rqb.build().fetch_all(&state.pool).await.unwrap_or_default();

    let mut merged: std::collections::BTreeMap<String, Value> = std::collections::BTreeMap::new();
    for r in mrows {
        let p: String = r.try_get("periodo").unwrap_or_default();
        merged.insert(
            p.clone(),
            json!({
                "periodo": p,
                "pim": round2(r.try_get::<f64, _>("pim").unwrap_or(0.0)),
                "devengado": round2(r.try_get::<f64, _>("devengado").unwrap_or(0.0)),
                "reclamos_operacionales": 0,
                "reclamos_comerciales": 0
            }),
        );
    }
    for r in rrows {
        let p: String = r.try_get("periodo").unwrap_or_default();
        let entry = merged.entry(p.clone()).or_insert_with(|| {
            json!({
                "periodo": p,
                "pim": 0.0,
                "devengado": 0.0,
                "reclamos_operacionales": 0,
                "reclamos_comerciales": 0
            })
        });
        entry["reclamos_operacionales"] = json!(r.try_get::<i64, _>("operacionales").unwrap_or(0));
        entry["reclamos_comerciales"] = json!(r.try_get::<i64, _>("comerciales").unwrap_or(0));
    }

    let series: Vec<Value> = merged.into_values().collect();
    // Elasticidad simple entre primer y último punto anual con datos
    let mut elasticidad: Value = Value::Null;
    if series.len() >= 2 {
        let first = &series[0];
        let last = &series[series.len() - 1];
        let d0 = first["devengado"].as_f64().unwrap_or(0.0);
        let d1 = last["devengado"].as_f64().unwrap_or(0.0);
        let r0 = first["reclamos_operacionales"].as_i64().unwrap_or(0) as f64;
        let r1 = last["reclamos_operacionales"].as_i64().unwrap_or(0) as f64;
        if d0 > 0.0 && r0 > 0.0 && (d1 - d0).abs() > 1e-6 {
            let pct_d = (d1 - d0) / d0;
            let pct_r = (r1 - r0) / r0;
            elasticidad = json!(round2(pct_r / pct_d));
        }
    }

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "fuente_poblacion": fuente_poblacion_censo_2017(),
            "granularidad": gran,
            "cod_ubi": cod_ubi,
            "elasticidad_post_inversion": elasticidad,
            "series": series
        }),
    )
}

pub async fn get_ranking(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match MefFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let (limit, offset) = match parse_pagination(&params, 50, 200) {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let cuadrante = opt_str(&params, "cuadrante").map(|s| s.to_uppercase());
    let mut rows = match load_territory_matrix(&state.pool, &filter, false).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };
    if let Some(ref c) = cuadrante {
        rows.retain(|r| r.cuadrante == c.as_str());
    }
    let sort_key = opt_str(&params, "sort").unwrap_or("reclamos");
    let asc = opt_str(&params, "order").map(|s| s.eq_ignore_ascii_case("asc")).unwrap_or(false);
    rows.sort_by(|a, b| {
        let ord = match sort_key {
            "pim" => a.pim.partial_cmp(&b.pim),
            "devengado" => a.devengado.partial_cmp(&b.devengado),
            "ejecucion_pct" => a.ejecucion_pct.partial_cmp(&b.ejecucion_pct),
            _ => a.reclamos.partial_cmp(&b.reclamos),
        }
        .unwrap_or(std::cmp::Ordering::Equal);
        if asc { ord } else { ord.reverse() }
    });
    let total = rows.len();
    let items: Vec<Value> = rows
        .into_iter()
        .skip(offset as usize)
        .take(limit as usize)
        .map(|r| {
            json!({
                "cod_ubi": r.code,
                "departamento": r.departamento,
                "provincia": r.provincia,
                "distrito": r.distrito,
                "pia": r.pia,
                "pim": r.pim,
                "devengado": r.devengado,
                "ejecucion_pct": r.ejecucion_pct,
                "num_proyectos": r.num_proyectos,
                "devengado_per_capita": r.dev_per_capita,
                "reclamos": r.reclamos,
                "poblacion": r.poblacion,
                "tasa_reclamos_10k": r.tasa_reclamos_10k,
                "cuadrante": r.cuadrante
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "fuente_poblacion": fuente_poblacion_censo_2017(),
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items
        }),
    )
}

pub async fn export_ranking_csv(
    State(state): State<AppState>,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let filter = match MefFilter::from_params(&params) {
        Ok(f) => f,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let cuadrante = opt_str(&params, "cuadrante").map(|s| s.to_uppercase());
    let mut rows = match load_territory_matrix(&state.pool, &filter, false).await {
        Ok(v) => v,
        Err(e) => return db_err(e),
    };
    if let Some(ref c) = cuadrante {
        rows.retain(|r| r.cuadrante == c.as_str());
    }
    rows.truncate(MAX_EXPORT_ROWS as usize);
    let out: Vec<Vec<String>> = rows
        .into_iter()
        .map(|r| {
            vec![
                r.code,
                r.departamento,
                r.provincia,
                r.distrito,
                format!("{:.2}", r.pim),
                format!("{:.2}", r.devengado),
                format!("{:.2}", r.ejecucion_pct),
                r.dev_per_capita.map(|v| format!("{v:.2}")).unwrap_or_default(),
                r.reclamos.to_string(),
                r.cuadrante.to_string(),
            ]
        })
        .collect();

    csv_response(
        "mef_vs_conflictividad_ranking.csv",
        &[
            "COD_UBI", "DEPARTAMENTO", "PROVINCIA", "DISTRITO", "PIM",
            "DEVENGADO", "EJECUCION_PCT", "DEVENGADO_PER_CAPITA",
            "RECLAMOS_TRASS", "CUADRANTE",
        ],
        &out,
    )
}
