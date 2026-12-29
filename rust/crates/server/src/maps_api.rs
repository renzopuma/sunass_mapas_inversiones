use crate::contract::{compute_priority, PriorityInput};
use crate::core_api::{non_empty, push_project_filters, ProjectFilterParams, PERU_BBOX_SQL};
use crate::db::AppState;
use crate::error::{AppError, AppResult};
use crate::operator::{detect_operator, detect_operator_for_cp};
use axum::extract::{Query, State};
use axum::http::header::CACHE_CONTROL;
use axum::http::HeaderValue;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

const MAX_MAP_FEATURES: i64 = 5000;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/maps/investments-current.geojson", get(investments_geojson))
        .route("/maps/priorizacion.geojson", get(priorizacion_geojson))
        .route("/maps/boundaries.geojson", get(boundaries_geojson))
        .route("/maps/centros-poblados.geojson", get(centros_poblados_geojson))
        .route("/maps/district-choropleth.geojson", get(district_choropleth_geojson))
        .route("/maps/ccpp-choropleth.geojson", get(ccpp_choropleth_geojson))
        .route("/maps/cuencas-aqueduct.geojson", get(cuencas_aqueduct_geojson))
        .route("/maps/diagnostic-clusters.geojson", get(diagnostic_clusters_geojson))
}

fn geojson_cached_response(body: Value) -> Response {
    let mut resp = Json(body).into_response();
    resp.headers_mut().insert(
        CACHE_CONTROL,
        HeaderValue::from_static("public, max-age=300"),
    );
    resp
}

fn cp_indicator_label(ind: &str) -> Option<(&'static str, &'static str)> {
    match ind {
        "poblacion_censada" => Some(("Población censada 2017", "poblacion_censada")),
        "agua_red_publica_pct" => Some(("Agua: red pública (%)", "agua_red_publica_pct")),
        "agua_servicio_diario_pct" => Some(("Agua: servicio todos los días (%)", "agua_servicio_diario_pct")),
        "desague_red_publica_pct" => Some(("Desagüe: red pública (%)", "desague_red_publica_pct")),
        "nbi_poblacion_al_menos_una_pct" => Some(("Población con al menos una NBI (%)", "nbi_poblacion_al_menos_una_pct")),
        "educacion_promedio_anios_25mas" => Some(("Años promedio de educación (25+)", "educacion_promedio_anios_25mas")),
        _ => None,
    }
}

fn cp_indicator_denominator(ind: &str) -> Option<&'static str> {
    match ind {
        "agua_red_publica_pct" => Some("viviendas_agua_respuesta"),
        "agua_servicio_diario_pct" => Some("viviendas_continuidad_respuesta"),
        "desague_red_publica_pct" => Some("viviendas_saneamiento_respuesta"),
        "nbi_poblacion_al_menos_una_pct" => Some("poblacion_censada"),
        "educacion_promedio_anios_25mas" => Some("personas_25mas_educacion_respuesta"),
        _ => None,
    }
}

fn env_indicator_label(ind: &str) -> Option<&'static str> {
    match ind {
        "ndvi" => Some("Vegetación (NDVI)"),
        "ndwi" => Some("Humedad/agua superficial (NDWI)"),
        "ndmi" => Some("Humedad de vegetación (NDMI)"),
        "mndwi" => Some("Agua superficial (MNDWI)"),
        "water_area_pct" => Some("Área de agua superficial (%)"),
        "precipitation_monthly_mm" => Some("Precipitación mensual IMERG (mm)"),
        "precipitation_anomaly_pct" => Some("Anomalía de precipitación IMERG (%)"),
        "soil_moisture_surface" => Some("Humedad superficial del suelo (m³/m³)"),
        "flooded_area_pct" => Some("Área inundada Sentinel-1 (%)"),
        "water_storage_anomaly" => Some("Anomalía de almacenamiento GRACE-FO"),
        _ => None,
    }
}

// ============================================================================
// /api/maps/investments-current.geojson
// ============================================================================

async fn investments_geojson(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Response> {
    let limit = q
        .limit
        .as_deref()
        .and_then(|s| s.parse::<i64>().ok())
        .map(|v| v.clamp(1, MAX_MAP_FEATURES))
        .unwrap_or(MAX_MAP_FEATURES);

    let mut count_qb = QueryBuilder::<Postgres>::new("SELECT COUNT(*) FROM core_investmentproject p WHERE ");
    push_project_filters(&mut count_qb, &q, false);
    count_qb.push(" AND ");
    count_qb.push(PERU_BBOX_SQL);
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await?;

    let mut data_qb = QueryBuilder::<Postgres>::new(
        "SELECT p.id, p.codigo_inversion, p.nombre, p.descripcion, p.entidad, p.estado, \
         p.departamento, p.provincia, p.distrito, p.ubigeo, p.nivel, p.latitud, p.longitud, \
         p.costo_actualizado::float8 AS costo_actualizado, p.avance_ejecucion, p.raw_payload \
         FROM core_investmentproject p WHERE ",
    );
    push_project_filters(&mut data_qb, &q, false);
    data_qb.push(" AND ");
    data_qb.push(PERU_BBOX_SQL);
    data_qb.push(" ORDER BY p.codigo_inversion LIMIT ");
    data_qb.push_bind(limit);

    let rows = data_qb.build().fetch_all(&state.pool).await?;
    let mut features = Vec::with_capacity(rows.len());

    for r in rows {
        let id: i64 = r.try_get("id")?;
        let codigo_inversion: String = r.try_get("codigo_inversion").unwrap_or_default();
        let nombre: String = r.try_get("nombre").unwrap_or_default();
        let descripcion: String = r.try_get("descripcion").unwrap_or_default();
        let entidad: String = r.try_get("entidad").unwrap_or_default();
        let estado: String = r.try_get("estado").unwrap_or_default();
        let departamento: String = r.try_get("departamento").unwrap_or_default();
        let provincia: String = r.try_get("provincia").unwrap_or_default();
        let distrito: String = r.try_get("distrito").unwrap_or_default();
        let ubigeo_raw: String = r.try_get::<String, _>("ubigeo").unwrap_or_default().trim().to_string();
        let nivel: String = r.try_get("nivel").unwrap_or_default();
        let lat: f64 = r.try_get("latitud")?;
        let lon: f64 = r.try_get("longitud")?;
        let costo: Option<f64> = r.try_get("costo_actualizado").ok().flatten();
        let avance: Option<f64> = r.try_get("avance_ejecucion").ok().flatten();
        let raw_val: Value = r.try_get("raw_payload").unwrap_or_else(|_| json!({}));
        let raw = raw_val.as_object().cloned().unwrap_or_default();

        let op_info = detect_operator(&entidad, &nombre, &descripcion, &departamento, &provincia, &distrito, &nivel, &raw);
        let op_obj = op_info.as_object();
        let es_eps = op_obj.and_then(|o| o.get("category")).and_then(|v| v.as_str()) == Some("EPS")
            || op_obj.and_then(|o| o.get("tipo_prestador")).and_then(|v| v.as_str()) == Some("EPS");
        let op_display = op_obj
            .and_then(|o| o.get("nombre_prestador").or_else(|| o.get("label")))
            .and_then(|v| v.as_str())
            .map(str::to_string)
            .unwrap_or_else(|| if entidad.is_empty() { "Prestador Municipal".into() } else { entidad.clone() });

        let est_up = estado.to_uppercase();
        let cierre = est_up.contains("CERRAD") || est_up.contains("LIQUID");
        let ubigeo_opt = if ubigeo_raw.is_empty() { None } else { Some(ubigeo_raw.as_str()) };
        let ubigeo_dep = ubigeo_opt.and_then(|u| u.get(..2));
        let ubigeo_prov = ubigeo_opt.and_then(|u| u.get(..4));

        features.push(json!({
            "type": "Feature",
            "id": id,
            "geometry": { "type": "Point", "coordinates": [lon, lat] },
            "properties": {
                "id": id,
                "codigo_inversion": codigo_inversion,
                "nombre": nombre,
                "entidad": entidad,
                "departamento": departamento,
                "provincia": provincia,
                "distrito": distrito,
                "ubigeo": ubigeo_opt,
                "ubigeo_dep": ubigeo_dep,
                "ubigeo_prov": ubigeo_prov,
                "costo_actualizado": costo,
                "avance_ejecucion": avance,
                "porcentaje_ejecucion_financiera": avance,
                "es_eps": es_eps,
                "operador_display": op_display,
                "operador_info": op_info,
                "tipo_prestador": op_obj.and_then(|o| o.get("tipo_prestador")).cloned().unwrap_or(Value::Null),
                "nombre_prestador": op_obj.and_then(|o| o.get("nombre_prestador")).cloned().unwrap_or(Value::Null),
                "ssi_url": format!("https://ofi5.mef.gob.pe/ssi/Ssi/Index?codigo={codigo_inversion}"),
                "registro_cierre": if cierre { "CERRADO" } else { "EN EJECUCIÓN" },
                "tiene_cierre": cierre,
                "alerta_resiliencia": "Requiere MERESE / Protección de Cabecera",
            }
        }));
    }

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "features": features,
        "total": total,
        "truncated": total > limit,
    })))
}

// ============================================================================
// /api/maps/priorizacion.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct PriorizacionMapParams {
    limit: Option<String>,
    offset: Option<String>,
    departamento: Option<String>,
    provincia: Option<String>,
    cuenca: Option<String>,
    solo_brecha: Option<String>,
}

async fn priorizacion_geojson(
    State(state): State<AppState>,
    Query(q): Query<PriorizacionMapParams>,
) -> AppResult<Response> {
    let limit = match q.limit.as_deref() {
        Some(raw) => raw
            .parse::<i64>()
            .map_err(|_| AppError::BadRequest("Invalid limit or offset parameter.".into()))?
            .clamp(1, 500),
        None => 200,
    };
    let offset = match q.offset.as_deref() {
        Some(raw) => raw
            .parse::<i64>()
            .map_err(|_| AppError::BadRequest("Invalid limit or offset parameter.".into()))?
            .max(0),
        None => 0,
    };
    let solo_brecha = q
        .solo_brecha
        .as_deref()
        .is_some_and(|v| matches!(v, "1" | "true" | "yes"));

    let mut where_sql = String::from(" WHERE cp.geometry IS NOT NULL ");
    let mut binds: Vec<String> = Vec::new();
    if let Some(dept) = non_empty(q.departamento.as_deref()) {
        binds.push(dept.to_string());
        where_sql.push_str(&format!(" AND LOWER(d.name) = LOWER(${}) ", binds.len()));
    }
    if let Some(prov) = non_empty(q.provincia.as_deref()) {
        binds.push(prov.to_string());
        where_sql.push_str(&format!(" AND LOWER(pr.name) = LOWER(${}) ", binds.len()));
    }
    if let Some(cuenca) = non_empty(q.cuenca.as_deref()) {
        if cuenca.chars().all(|c| c.is_ascii_digit()) {
            binds.push(cuenca.to_string());
            let idx = binds.len();
            where_sql.push_str(&format!(" AND (c.codigo_hydrosheds = ${idx} OR c.id::text = ${idx}) "));
        } else {
            binds.push(cuenca.to_string());
            where_sql.push_str(&format!(" AND c.codigo_hydrosheds = ${} ", binds.len()));
        }
    }
    if solo_brecha {
        where_sql.push_str(
            " AND NOT EXISTS (SELECT 1 FROM core_projectcentropoblado pcp \
              JOIN core_investmentproject p ON p.id = pcp.project_id \
              WHERE pcp.centro_poblado_id = cp.id AND p.active = true) ",
        );
    }

    let candidate_limit = (offset + limit * 5).max(300).min(2000);
    let sql = format!(
        "SELECT cp.codigo_inei, cp.nombre, cp.poblacion, \
         ST_X(cp.geometry::geometry) AS lon, ST_Y(cp.geometry::geometry) AS lat, \
         d.name AS dept_name, pr.name AS prov_name, di.name AS dist_name, \
         c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         (c2017.id IS NOT NULL) AS has_censo, \
         c2017.agua_red_publica_pct, c2017.desague_red_publica_pct, \
         c2017.nbi_poblacion_al_menos_una_pct, c2017.sin_disposicion_sanitaria_pct, \
         c2017.educacion_baja_25mas_pct, \
         (SELECT COUNT(*) FROM core_projectcentropoblado pcp \
          JOIN core_investmentproject p ON pcp.project_id = p.id \
          WHERE pcp.centro_poblado_id = cp.id AND p.active = true) AS active_projects \
         FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit di ON cp.distrito_id = di.id \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         {where_sql} \
         ORDER BY c2017.agua_red_publica_pct ASC NULLS LAST, cp.poblacion DESC NULLS LAST \
         LIMIT {candidate_limit}"
    );
    let mut query = sqlx::query(&sql);
    for b in &binds {
        query = query.bind(b);
    }
    let rows = query.fetch_all(&state.pool).await?;

    let mut calculated: Vec<(f64, i32, Value)> = Vec::new();
    for r in rows {
        let lon: Option<f64> = r.try_get("lon").ok().flatten();
        let lat: Option<f64> = r.try_get("lat").ok().flatten();
        let (Some(x), Some(y)) = (lon, lat) else {
            continue;
        };
        if x == 0.0 && y == 0.0 {
            continue;
        }
        let codigo_inei: String = r.try_get("codigo_inei").unwrap_or_default();
        let pob: i32 = r.try_get::<Option<i32>, _>("poblacion").ok().flatten().unwrap_or(0);
        let cuenca_nombre: Option<String> = r.try_get("cuenca_nombre").ok().flatten();

        let p_data = compute_priority(&PriorityInput {
            agua_red_publica_pct: r.try_get("agua_red_publica_pct").ok().flatten(),
            desague_red_publica_pct: r.try_get("desague_red_publica_pct").ok().flatten(),
            nbi_poblacion_al_menos_una_pct: r.try_get("nbi_poblacion_al_menos_una_pct").ok().flatten(),
            sin_disposicion_sanitaria_pct: r.try_get("sin_disposicion_sanitaria_pct").ok().flatten(),
            educacion_baja_25mas_pct: r.try_get("educacion_baja_25mas_pct").ok().flatten(),
            has_censo: r.try_get("has_censo").unwrap_or(false),
            cuenca_nombre: cuenca_nombre.clone(),
            cuenca_bivar_cls: r.try_get("cuenca_bivar").ok().flatten(),
            active_projects: r.try_get("active_projects").unwrap_or(0),
        });
        let score = p_data["score"].as_f64().unwrap_or(50.0);

        let feat = json!({
            "type": "Feature",
            "id": codigo_inei,
            "geometry": { "type": "Point", "coordinates": [x, y] },
            "properties": {
                "codigo_inei": codigo_inei,
                "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
                "departamento": r.try_get::<Option<String>, _>("dept_name").ok().flatten().unwrap_or_default(),
                "provincia": r.try_get::<Option<String>, _>("prov_name").ok().flatten().unwrap_or_default(),
                "distrito": r.try_get::<Option<String>, _>("dist_name").ok().flatten().unwrap_or_default(),
                "poblacion": pob,
                "score": score,
                "urgency": p_data["urgency"],
                "urgency_label": p_data["urgency_label"],
                "recommendation": p_data["recommendation"],
                "active_projects": p_data["active_projects"],
                "cuenca": cuenca_nombre.unwrap_or_else(|| "No asignada".into()),
            }
        });
        calculated.push((score, pob, feat));
    }

    calculated.sort_by(|a, b| {
        b.0.partial_cmp(&a.0)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| b.1.cmp(&a.1))
    });
    let start = (offset as usize).min(calculated.len());
    let end = (start + limit as usize).min(calculated.len());
    let features: Vec<Value> = calculated[start..end].iter().map(|x| x.2.clone()).collect();

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "features": features,
        "total": features.len(),
    })))
}

// ============================================================================
// /api/maps/boundaries.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct BoundariesParams {
    level: Option<String>,
    name: Option<String>,
    parent: Option<String>,
}

async fn boundaries_geojson(
    State(state): State<AppState>,
    Query(q): Query<BoundariesParams>,
) -> AppResult<Response> {
    let level = q
        .level
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("DEPARTMENT")
        .to_uppercase();

    let mut qb = QueryBuilder::<Postgres>::new(
        "SELECT u.id, u.code, u.name, u.level, p.name AS parent_name, \
         ST_AsGeoJSON(u.geometry) AS geojson_str, \
         ti.ndwi, ti.ndvi, ti.precipitation_monthly_mm, ti.wri_cls, ti.wri_label, \
         ti.cuenca_nombre, ti.poblacion, ti.total_ccpp, ti.deficit_agua_promedio \
         FROM core_administrativeunit u \
         LEFT JOIN core_administrativeunit p ON u.parent_id = p.id \
         LEFT JOIN core_administrativeunit gp ON p.parent_id = gp.id \
         LEFT JOIN core_territorialindicator ti ON ti.admin_unit_id = u.id \
         WHERE u.level = ",
    );
    qb.push_bind(level.clone());
    qb.push(" AND u.geometry IS NOT NULL ");

    if let Some(name) = non_empty(q.name.as_deref()) {
        qb.push(" AND (LOWER(u.name) = LOWER(");
        qb.push_bind(name.to_string());
        qb.push(") OR u.code = ");
        qb.push_bind(name.to_string());
        qb.push(") ");
    }
    if let Some(parent) = non_empty(q.parent.as_deref()) {
        qb.push(" AND (LOWER(p.name) = LOWER(");
        qb.push_bind(parent.to_string());
        qb.push(") OR p.code = ");
        qb.push_bind(parent.to_string());
        qb.push(" OR LOWER(gp.name) = LOWER(");
        qb.push_bind(parent.to_string());
        qb.push(") OR gp.code = ");
        qb.push_bind(parent.to_string());
        qb.push(") ");
    }
    qb.push(" ORDER BY u.level, u.name");

    let rows = qb.build().fetch_all(&state.pool).await?;
    let features: Vec<Value> = rows
        .iter()
        .map(|r| {
            let code: String = r.try_get("code").unwrap_or_default();
            let gj_str: Option<String> = r.try_get("geojson_str").ok().flatten();
            let geom = gj_str
                .and_then(|s| serde_json::from_str::<Value>(&s).ok())
                .unwrap_or(Value::Null);
            json!({
                "type": "Feature",
                "id": code,
                "geometry": geom,
                "properties": {
                    "id": r.try_get::<i64, _>("id").unwrap_or_default(),
                    "code": code,
                    "name": r.try_get::<String, _>("name").unwrap_or_default(),
                    "level": r.try_get::<String, _>("level").unwrap_or_default(),
                    "parent_name": r.try_get::<Option<String>, _>("parent_name").ok().flatten().unwrap_or_default(),
                    "ndwi": r.try_get::<Option<f64>, _>("ndwi").ok().flatten(),
                    "ndvi": r.try_get::<Option<f64>, _>("ndvi").ok().flatten(),
                    "precipitation": r.try_get::<Option<f64>, _>("precipitation_monthly_mm").ok().flatten(),
                    "wri_cls": r.try_get::<Option<i16>, _>("wri_cls").ok().flatten(),
                    "wri_label": r.try_get::<Option<String>, _>("wri_label").ok().flatten(),
                    "cuenca_nombre": r.try_get::<Option<String>, _>("cuenca_nombre").ok().flatten(),
                    "poblacion": r.try_get::<Option<i32>, _>("poblacion").ok().flatten().unwrap_or(0),
                    "total_ccpp": r.try_get::<Option<i32>, _>("total_ccpp").ok().flatten().unwrap_or(0),
                    "deficit_agua": r.try_get::<Option<f64>, _>("deficit_agua_promedio").ok().flatten(),
                }
            })
        })
        .collect();

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "total": features.len(),
        "features": features,
        "level": level,
    })))
}

// ============================================================================
// /api/maps/centros-poblados.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct CpGeoParams {
    limit: Option<String>,
    indicator: Option<String>,
    geometry: Option<String>,
    departamento: Option<String>,
    provincia: Option<String>,
    distrito: Option<String>,
}

fn censo_column_for_indicator(indicator: &str) -> Option<&'static str> {
    match indicator {
        "poblacion_censada" => Some("c2017.poblacion_censada::float8"),
        "agua_red_publica_pct" => Some("c2017.agua_red_publica_pct"),
        "agua_servicio_diario_pct" => Some("c2017.agua_servicio_diario_pct"),
        "desague_red_publica_pct" => Some("c2017.desague_red_publica_pct"),
        "nbi_poblacion_al_menos_una_pct" => Some("c2017.nbi_poblacion_al_menos_una_pct"),
        "educacion_promedio_anios_25mas" => Some("c2017.educacion_promedio_anios_25mas"),
        _ => None,
    }
}

fn push_cp_admin_filters<'a>(qb: &mut QueryBuilder<'a, Postgres>, q: &CpGeoParams) {
    qb.push(" cp.geometry IS NOT NULL ");
    if let Some(d) = non_empty(q.departamento.as_deref()) {
        qb.push(" AND LOWER(d.name) = LOWER(");
        qb.push_bind(d.to_string());
        qb.push(") ");
    }
    if let Some(p) = non_empty(q.provincia.as_deref()) {
        qb.push(" AND LOWER(pr.name) = LOWER(");
        qb.push_bind(p.to_string());
        qb.push(") ");
    }
    if let Some(di) = non_empty(q.distrito.as_deref()) {
        qb.push(" AND LOWER(dist.name) = LOWER(");
        qb.push_bind(di.to_string());
        qb.push(") ");
    }
}

async fn centros_poblados_geojson(
    State(state): State<AppState>,
    Query(q): Query<CpGeoParams>,
) -> AppResult<Response> {
    let limit = q
        .limit
        .as_deref()
        .and_then(|s| s.parse::<i64>().ok())
        .map(|v| v.clamp(1, MAX_MAP_FEATURES))
        .unwrap_or(MAX_MAP_FEATURES);

    let raw_ind = q.indicator.as_deref().unwrap_or("poblacion_censada");
    let (ind_label, indicator) = cp_indicator_label(raw_ind).unwrap_or(("Población censada 2017", "poblacion_censada"));
    let use_coverage = q
        .geometry
        .as_deref()
        .map(|g| !g.eq_ignore_ascii_case("point"))
        .unwrap_or(true);

    let mut count_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*) FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit dist ON cp.distrito_id = dist.id \
         WHERE ",
    );
    push_cp_admin_filters(&mut count_qb, &q);
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await?;

    let inv_rows = if let Some(d) = non_empty(q.departamento.as_deref()) {
        sqlx::query(
            "SELECT pcp.centro_poblado_id, COALESCE(SUM(p.costo_actualizado), 0)::float8 AS monto, COUNT(p.id) AS cnt \
             FROM core_projectcentropoblado pcp \
             JOIN core_investmentproject p ON pcp.project_id = p.id \
             JOIN core_centropoblado cp ON pcp.centro_poblado_id = cp.id \
             JOIN core_administrativeunit d ON cp.departamento_id = d.id \
             WHERE LOWER(d.name) = LOWER($1) AND p.active = true \
             GROUP BY pcp.centro_poblado_id",
        )
        .bind(d)
        .fetch_all(&state.pool)
        .await
        .unwrap_or_else(|e| {
            tracing::warn!(error = %e, departamento = %d, "centros_poblados_geojson: inv_rows query failed");
            Vec::new()
        })
    } else {
        sqlx::query(
            "SELECT pcp.centro_poblado_id, COALESCE(SUM(p.costo_actualizado), 0)::float8 AS monto, COUNT(p.id) AS cnt \
             FROM core_projectcentropoblado pcp \
             JOIN core_investmentproject p ON pcp.project_id = p.id \
             WHERE p.active = true \
             GROUP BY pcp.centro_poblado_id",
        )
        .fetch_all(&state.pool)
        .await
        .unwrap_or_else(|e| {
            tracing::warn!(error = %e, "centros_poblados_geojson: global inv_rows query failed");
            Vec::new()
        })
    };

    let mut inv_map: HashMap<i64, (f64, i64)> = HashMap::new();
    for ir in inv_rows {
        if let Ok(cid) = ir.try_get::<i64, _>("centro_poblado_id") {
            inv_map.insert(
                cid,
                (
                    ir.try_get::<f64, _>("monto").unwrap_or(0.0),
                    ir.try_get::<i64, _>("cnt").unwrap_or(0),
                ),
            );
        }
    }

    let censo_col = censo_column_for_indicator(indicator).unwrap_or("c2017.poblacion_censada::float8");

    let mut data_qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT cp.id, cp.codigo_inei, cp.nombre, cp.poblacion, cp.fuente, cp.geometry_method, \
         (cp.coverage IS NOT NULL) AS has_cov, \
         ST_AsGeoJSON(CASE WHEN {} AND cp.coverage IS NOT NULL THEN cp.coverage ELSE cp.geometry::geometry END) AS gj, \
         d.name AS dept_name, pr.name AS prov_name, dist.name AS dist_name, \
         {censo_col} AS ind_val, c2017.fuente AS censo_fuente \
         FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit dist ON cp.distrito_id = dist.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         WHERE ",
        if use_coverage { "true" } else { "false" }
    ));
    push_cp_admin_filters(&mut data_qb, &q);
    data_qb.push(" ORDER BY cp.nombre, cp.codigo_inei LIMIT ");
    data_qb.push_bind(limit);

    let rows = data_qb.build().fetch_all(&state.pool).await?;
    let mut features = Vec::with_capacity(rows.len());
    let mut values: Vec<f64> = Vec::new();

    for r in rows {
        let Some(gj_str) = r.try_get::<Option<String>, _>("gj").ok().flatten() else {
            continue;
        };
        let Ok(geometry) = serde_json::from_str::<Value>(&gj_str) else {
            continue;
        };
        let cp_id: i64 = r.try_get("id")?;
        let codigo_inei: String = r.try_get("codigo_inei").unwrap_or_default();
        let nombre: String = r.try_get("nombre").unwrap_or_default();
        let pob: Option<i32> = r.try_get("poblacion").ok().flatten();
        let dept_name: Option<String> = r.try_get("dept_name").ok().flatten();
        let prov_name: Option<String> = r.try_get("prov_name").ok().flatten();
        let dist_name: Option<String> = r.try_get("dist_name").ok().flatten();
        let has_cov: bool = r.try_get("has_cov").unwrap_or(false);
        let geom_method: String = r.try_get("geometry_method").unwrap_or_else(|_| "point_only".into());

        let ind_val: Option<f64> = r.try_get("ind_val").ok().flatten();
        let value = if indicator == "poblacion_censada" {
            ind_val.or_else(|| pob.map(|v| v as f64))
        } else {
            ind_val
        };
        if let Some(v) = value {
            values.push(v);
        }

        let cp_op = detect_operator_for_cp(
            Some(&nombre),
            pob,
            dept_name.as_deref(),
            prov_name.as_deref(),
            dist_name.as_deref(),
        );
        let (inv_monto, inv_count) = inv_map.get(&cp_id).copied().unwrap_or((0.0, 0));
        let censo_fuente: Option<String> = r.try_get("censo_fuente").ok().flatten();
        let cp_fuente: String = r.try_get("fuente").unwrap_or_default();

        features.push(json!({
            "type": "Feature",
            "id": codigo_inei,
            "geometry": geometry,
            "properties": {
                "codigo_inei": codigo_inei,
                "nombre": nombre,
                "departamento": dept_name,
                "provincia": prov_name,
                "distrito": dist_name,
                "poblacion": pob,
                "monto_inversion": inv_monto,
                "proyectos_count": inv_count,
                "operador_info": cp_op,
                "tipo_prestador": cp_op.get("tipo_prestador"),
                "nombre_prestador": cp_op.get("nombre_prestador"),
                "value": value,
                "indicator": indicator,
                "indicator_label": ind_label,
                "fuente": censo_fuente.filter(|s| !s.is_empty()).unwrap_or(cp_fuente),
                "geometry_method": if has_cov && use_coverage { geom_method } else { "point_only".into() },
            }
        }));
    }

    let min_val = values.iter().copied().reduce(f64::min);
    let max_val = values.iter().copied().reduce(f64::max);

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "features": features,
        "total": total,
        "truncated": total > limit,
        "indicator": indicator,
        "indicator_label": ind_label,
        "available_count": values.len(),
        "min_value": min_val,
        "max_value": max_val,
    })))
}

// ============================================================================
// /api/maps/district-choropleth.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct DistrictChoroplethParams {
    layer: Option<String>,
    indicator: Option<String>,
    #[serde(flatten)]
    project_filters: ProjectFilterParams,
}

async fn district_choropleth_geojson(
    State(state): State<AppState>,
    Query(q): Query<DistrictChoroplethParams>,
) -> AppResult<Response> {
    let layer = match q.layer.as_deref() {
        Some("ccpp") => "ccpp",
        _ => "investments",
    };
    let raw_ind = q.indicator.as_deref().unwrap_or("poblacion_censada");
    let (ind_label, indicator) = cp_indicator_label(raw_ind).unwrap_or(("Población censada 2017", "poblacion_censada"));
    let dept_filter = non_empty(q.project_filters.departamento.as_deref()).map(str::to_string);
    let tolerance = if dept_filter.is_some() { 0.001_f64 } else { 0.008_f64 };

    let mut units_qb = QueryBuilder::<Postgres>::new(
        "SELECT u.code, u.name, p.name AS prov_name, d.name AS dept_name, \
         ST_AsGeoJSON(ST_SimplifyPreserveTopology(u.geometry, ",
    );
    units_qb.push_bind(tolerance);
    units_qb.push(
        ")) AS gj \
         FROM core_administrativeunit u \
         LEFT JOIN core_administrativeunit p ON u.parent_id = p.id \
         LEFT JOIN core_administrativeunit d ON p.parent_id = d.id \
         WHERE u.level = 'DISTRICT' AND u.geometry IS NOT NULL ",
    );
    if let Some(ref dept) = dept_filter {
        units_qb.push(" AND LOWER(d.name) = LOWER(");
        units_qb.push_bind(dept.clone());
        units_qb.push(") ");
    }
    units_qb.push(" ORDER BY u.name");
    let units = units_qb.build().fetch_all(&state.pool).await?;

    let mut values_by_district: HashMap<String, f64> = HashMap::new();
    let mut project_counts: HashMap<String, i64> = HashMap::new();
    let label: &str;

    if layer == "investments" {
        let mut pqb = QueryBuilder::<Postgres>::new(
            "SELECT p.ubigeo, SUM(p.costo_actualizado)::float8 AS total, COUNT(p.id) AS projects \
             FROM core_investmentproject p WHERE ",
        );
        push_project_filters(&mut pqb, &q.project_filters, false);
        pqb.push(" AND p.ubigeo <> '' GROUP BY p.ubigeo");
        let rows = pqb.build().fetch_all(&state.pool).await?;
        for r in rows {
            let ubigeo: String = r.try_get("ubigeo")?;
            if let Ok(Some(tot)) = r.try_get::<Option<f64>, _>("total") {
                values_by_district.insert(ubigeo.clone(), tot);
            }
            project_counts.insert(ubigeo, r.try_get::<i64, _>("projects").unwrap_or(0));
        }
        label = "Monto actualizado de inversión (S/)";
    } else {
        let den_col = cp_indicator_denominator(indicator);
        let val_expr = if indicator == "poblacion_censada" {
            "COALESCE(c2017.poblacion_censada, cp.poblacion)::float8"
        } else {
            censo_column_for_indicator(indicator)
                .unwrap_or("COALESCE(c2017.poblacion_censada, cp.poblacion)::float8")
        };
        let weight_expr = match den_col {
            Some(dc) => format!("c2017.{dc}::float8"),
            None => "1.0::float8".to_string(),
        };

        let mut cp_qb = QueryBuilder::<Postgres>::new(format!(
            "SELECT COALESCE(dist.code, LEFT(cp.ubigeo, 6)) AS dcode, \
             {val_expr} AS val, {weight_expr} AS weight \
             FROM core_centropoblado cp \
             LEFT JOIN core_administrativeunit dist ON cp.distrito_id = dist.id \
             LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
             LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
             WHERE 1=1 "
        ));
        if let Some(ref dept) = dept_filter {
            cp_qb.push(" AND LOWER(d.name) = LOWER(");
            cp_qb.push_bind(dept.clone());
            cp_qb.push(") ");
        }
        let cp_rows = cp_qb.build().fetch_all(&state.pool).await?;
        let mut totals: HashMap<String, (f64, f64)> = HashMap::new();
        for r in cp_rows {
            let dcode: String = r.try_get::<Option<String>, _>("dcode").ok().flatten().unwrap_or_default();
            let val: Option<f64> = r.try_get("val").ok().flatten();
            let weight: Option<f64> = r.try_get("weight").ok().flatten();
            if let (Some(v), Some(w)) = (val, weight) {
                if w > 0.0 && v.is_finite() && w.is_finite() {
                    let entry = totals.entry(dcode).or_insert((0.0, 0.0));
                    entry.0 += v * w;
                    entry.1 += w;
                }
            }
        }
        for (dc, (num, den)) in totals {
            values_by_district.insert(
                dc,
                if indicator == "poblacion_censada" { num } else { num / den },
            );
        }
        label = ind_label;
    }

    let mut features = Vec::with_capacity(units.len());
    let mut values = Vec::new();
    for u in units {
        let code: String = u.try_get("code")?;
        let gj_str: Option<String> = u.try_get("gj").ok().flatten();
        let geom = gj_str
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .unwrap_or(Value::Null);
        let value = values_by_district.get(&code).copied();
        if let Some(v) = value {
            values.push(v);
        }
        let proj_cnt = if layer == "investments" {
            Some(project_counts.get(&code).copied().unwrap_or(0))
        } else {
            None
        };
        features.push(json!({
            "type": "Feature",
            "id": code,
            "geometry": geom,
            "properties": {
                "ubigeo": code,
                "distrito": u.try_get::<String, _>("name").unwrap_or_default(),
                "provincia": u.try_get::<Option<String>, _>("prov_name").ok().flatten(),
                "departamento": u.try_get::<Option<String>, _>("dept_name").ok().flatten(),
                "value": value,
                "layer": layer,
                "indicator": if layer == "ccpp" { indicator } else { "monto_inversion" },
                "indicator_label": label,
                "proyectos": proj_cnt,
            }
        }));
    }

    let min_val = values.iter().copied().reduce(f64::min);
    let max_val = values.iter().copied().reduce(f64::max);

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "features": features,
        "total": features.len(),
        "available_count": values.len(),
        "min_value": min_val,
        "max_value": max_val,
        "layer": layer,
        "indicator": if layer == "ccpp" { indicator } else { "monto_inversion" },
        "indicator_label": label,
        "department": dept_filter,
        "source": "INEI · límites distritales oficiales",
    })))
}

// ============================================================================
// /api/maps/ccpp-choropleth.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct CcppChoroplethParams {
    layer: Option<String>,
    indicator: Option<String>,
    period: Option<String>,
    #[serde(flatten)]
    project_filters: ProjectFilterParams,
}

async fn ccpp_choropleth_geojson(
    State(state): State<AppState>,
    Query(q): Query<CcppChoroplethParams>,
) -> AppResult<Response> {
    let dept = non_empty(q.project_filters.departamento.as_deref())
        .ok_or_else(|| AppError::BadRequest("El parámetro departamento es obligatorio para la coropleta CCPP.".into()))?
        .to_string();

    let layer = match q.layer.as_deref() {
        Some("ccpp") => "ccpp",
        Some("environmental") => "environmental",
        _ => "investments",
    };

    let raw_ind = q.indicator.as_deref().unwrap_or("");
    let (indicator, label) = if layer == "ccpp" {
        let (lbl, ind) = cp_indicator_label(raw_ind).unwrap_or(("Población censada 2017", "poblacion_censada"));
        (ind, lbl)
    } else if layer == "environmental" {
        if let Some(lbl) = env_indicator_label(raw_ind) {
            (raw_ind, lbl)
        } else {
            ("ndvi", "Vegetación (NDVI)")
        }
    } else {
        ("monto_inversion", "Inversión vinculada al CCPP (S/)")
    };

    let mut inv_values: HashMap<String, (f64, i64)> = HashMap::new();
    let mut env_values: HashMap<String, (f64, String, Option<i32>)> = HashMap::new();
    let mut period_out: Option<NaiveDate> = None;

    if layer == "investments" {
        let mut lqb = QueryBuilder::<Postgres>::new(
            "SELECT cp.codigo_inei, SUM(p.costo_actualizado)::float8 AS total, COUNT(DISTINCT p.id) AS projects \
             FROM core_projectcentropoblado pcp \
             JOIN core_centropoblado cp ON pcp.centro_poblado_id = cp.id \
             JOIN core_administrativeunit d ON cp.departamento_id = d.id \
             JOIN core_investmentproject p ON pcp.project_id = p.id \
             WHERE LOWER(d.name) = LOWER(",
        );
        lqb.push_bind(dept.clone());
        lqb.push(") AND ");
        push_project_filters(&mut lqb, &q.project_filters, false);
        lqb.push(" GROUP BY cp.codigo_inei");
        let rows = lqb.build().fetch_all(&state.pool).await?;
        for r in rows {
            let code: String = r.try_get("codigo_inei")?;
            let total: f64 = r.try_get::<Option<f64>, _>("total").ok().flatten().unwrap_or(0.0);
            let cnt: i64 = r.try_get("projects").unwrap_or(0);
            inv_values.insert(code, (total, cnt));
        }
    } else if layer == "environmental" {
        let mut eqb = QueryBuilder::<Postgres>::new(
            "SELECT cp.codigo_inei, iv.mean_value, iv.quality_flag, iv.sample_count, iv.date \
             FROM catalog_indicatorvalue iv \
             JOIN core_centropoblado cp ON iv.centro_poblado_id = cp.id \
             JOIN core_administrativeunit d ON cp.departamento_id = d.id \
             JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
             WHERE LOWER(d.name) = LOWER(",
        );
        eqb.push_bind(dept.clone());
        eqb.push(") AND it.code = ");
        eqb.push_bind(indicator.to_string());
        eqb.push(" AND iv.aggregation_scope = 'CENTRO_POBLADO_PUNTO' ");

        if let Some(p_txt) = non_empty(q.period.as_deref()) {
            let (y_str, m_str) = p_txt
                .split_once('-')
                .ok_or_else(|| AppError::BadRequest("period debe usar formato YYYY-MM.".into()))?;
            let year = y_str
                .parse::<i32>()
                .map_err(|_| AppError::BadRequest("period debe usar formato YYYY-MM.".into()))?;
            let month = m_str
                .parse::<i32>()
                .map_err(|_| AppError::BadRequest("period debe usar formato YYYY-MM.".into()))?;
            if !(1..=12).contains(&month) {
                return Err(AppError::BadRequest("period debe usar formato YYYY-MM.".into()));
            }
            eqb.push(" AND EXTRACT(YEAR FROM iv.date) = ");
            eqb.push_bind(year);
            eqb.push(" AND EXTRACT(MONTH FROM iv.date) = ");
            eqb.push_bind(month);
        } else {
            let latest: Option<NaiveDate> = sqlx::query_scalar(
                "SELECT MAX(iv.date) FROM catalog_indicatorvalue iv \
                 JOIN core_centropoblado cp ON iv.centro_poblado_id = cp.id \
                 JOIN core_administrativeunit d ON cp.departamento_id = d.id \
                 JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
                 WHERE LOWER(d.name) = LOWER($1) AND it.code = $2 AND iv.aggregation_scope = 'CENTRO_POBLADO_PUNTO'",
            )
            .bind(&dept)
            .bind(indicator)
            .fetch_one(&state.pool)
            .await?;
            if let Some(ld) = latest {
                eqb.push(" AND iv.date = ");
                eqb.push_bind(ld);
            }
        }
        eqb.push(" ORDER BY iv.date ASC");
        let rows = eqb.build().fetch_all(&state.pool).await?;
        for r in rows {
            if period_out.is_none() {
                period_out = r.try_get("date").ok();
            }
            let code: String = r.try_get("codigo_inei")?;
            let mean: f64 = r.try_get("mean_value")?;
            let qf: String = r.try_get("quality_flag").unwrap_or_default();
            let sc: Option<i32> = r.try_get("sample_count").ok().flatten();
            env_values.insert(code, (mean, qf, sc));
        }
    }

    let censo_col = censo_column_for_indicator(indicator).unwrap_or("c2017.poblacion_censada::float8");

    let sql = format!(
        "SELECT cp.codigo_inei, cp.nombre, cp.poblacion, cp.geometry_method, \
         ST_AsGeoJSON(ST_SimplifyPreserveTopology(cp.coverage, 0.00012)) AS gj, \
         d.name AS dept_name, pr.name AS prov_name, dist.name AS dist_name, \
         c2017.poblacion_censada::float8 AS pob_censada, {censo_col} AS ind_val \
         FROM core_centropoblado cp \
         JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit dist ON cp.distrito_id = dist.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         WHERE LOWER(d.name) = LOWER($1) AND cp.coverage IS NOT NULL"
    );
    let rows = sqlx::query(&sql).bind(&dept).fetch_all(&state.pool).await?;

    let mut features = Vec::with_capacity(rows.len());
    let mut values = Vec::new();
    for r in rows {
        let code: String = r.try_get("codigo_inei")?;
        let gj_str: Option<String> = r.try_get("gj").ok().flatten();
        let geom = gj_str
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .unwrap_or(Value::Null);

        let (value, projects, qf, sc) = match layer {
            "investments" => match inv_values.get(&code) {
                Some((v, cnt)) => (Some(*v), Some(*cnt), None, None),
                None => (None, Some(0), None, None),
            },
            "ccpp" => {
                let v = if indicator == "poblacion_censada" {
                    r.try_get::<Option<f64>, _>("pob_censada")
                        .ok()
                        .flatten()
                        .or_else(|| r.try_get::<Option<i32>, _>("poblacion").ok().flatten().map(|p| p as f64))
                } else {
                    r.try_get::<Option<f64>, _>("ind_val").ok().flatten()
                };
                (v, None, None, None)
            }
            _ => match env_values.get(&code) {
                Some((v, qf_s, sc_v)) => (Some(*v), None, Some(qf_s.clone()), *sc_v),
                None => (None, None, None, None),
            },
        };

        if let Some(v) = value {
            values.push(v);
        }

        features.push(json!({
            "type": "Feature",
            "id": code,
            "geometry": geom,
            "properties": {
                "codigo_inei": code,
                "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
                "departamento": r.try_get::<Option<String>, _>("dept_name").ok().flatten(),
                "provincia": r.try_get::<Option<String>, _>("prov_name").ok().flatten(),
                "distrito": r.try_get::<Option<String>, _>("dist_name").ok().flatten(),
                "value": value,
                "projects": projects,
                "layer": layer,
                "indicator": indicator,
                "indicator_label": label,
                "geometry_method": r.try_get::<String, _>("geometry_method").unwrap_or_else(|_| "point_only".into()),
                "period": period_out.map(|d| d.to_string()),
                "quality_flag": qf,
                "sample_count": sc,
            }
        }));
    }

    let min_val = values.iter().copied().reduce(f64::min);
    let max_val = values.iter().copied().reduce(f64::max);

    let body = json!({
        "type": "FeatureCollection",
        "features": features,
        "total": features.len(),
        "available_count": values.len(),
        "min_value": min_val,
        "max_value": max_val,
        "layer": layer,
        "indicator": indicator,
        "indicator_label": label,
        "department": dept,
        "period": period_out.map(|d| d.to_string()),
        "source": if layer == "environmental" {
            "Indicadores ambientales satelitales agregados por CCPP"
        } else {
            "INEI · CCPP 2017; MEF mediante vínculos explícitos proyecto–CCPP"
        },
    });

    let mut resp = Json(body).into_response();
    resp.headers_mut()
        .insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    Ok(resp)
}

// ============================================================================
// /api/maps/cuencas-aqueduct.geojson
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct CuencasGeoParams {
    indicator: Option<String>,
}

fn bivar_description(cls: i16) -> &'static str {
    match cls {
        1 => "Riesgo Muy Bajo (Baja Demanda / Alta Oferta)",
        2 => "Riesgo Bajo (Baja Demanda / Alta Oferta)",
        3 => "Riesgo Bajo-Moderado",
        4 => "Riesgo Moderado-Bajo",
        5 => "Riesgo Moderado-Bajo (Demanda Baja-Media / Oferta Media)",
        6 => "Riesgo Medio",
        7 => "Riesgo Moderado (Demanda Media / Oferta Media-Alta)",
        8 => "Riesgo Medio-Moderado",
        9 => "Riesgo Moderado (Equilibrio Hídrico)",
        10 => "Riesgo Medio-Alto (Demanda Media-Alta / Oferta Media)",
        11 => "Riesgo Alto (Demanda Media-Alta / Oferta Baja)",
        12 => "Riesgo Alto (Presión por Demanda)",
        13 => "Riesgo Muy Alto (Demanda Alta / Oferta Media-Baja)",
        14 => "Riesgo Severo (Demanda Alta / Oferta Estacional)",
        15 => "Riesgo Crítico (Demanda Muy Alta / Oferta Baja)",
        16 => "Estrés Hídrico Extremo / Crisis Hídrica 2050 (WRI)",
        _ => "",
    }
}

fn format_bivar_label(bivar_cls: Option<i16>) -> String {
    bivar_cls
        .map(|c| {
            let d = bivar_description(c);
            if d.is_empty() { format!("Clase {c}") } else { d.to_string() }
        })
        .unwrap_or_else(|| "Sin dato".into())
}

async fn cuencas_aqueduct_geojson(
    State(state): State<AppState>,
    Query(q): Query<CuencasGeoParams>,
) -> AppResult<Response> {
    let indicator = q
        .indicator
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("bivar_cls")
        .to_lowercase();

    let rows = sqlx::query(
        "SELECT c.id, c.codigo_hydrosheds, c.nombre, c.nivel, \
         c.demanda_futura, c.oferta_futura, c.demand_cls, c.supply_cls, c.bivar_cls, \
         ST_AsGeoJSON(c.geometry, 5) AS gj, \
         (SELECT COUNT(*) FROM core_centropoblado cp WHERE cp.cuenca_id = c.id) AS ccpp_count \
         FROM core_cuenca c WHERE c.geometry IS NOT NULL",
    )
    .fetch_all(&state.pool)
    .await?;

    let mut features = Vec::with_capacity(rows.len());
    let mut values = Vec::new();

    for r in rows {
        let codigo: String = r.try_get("codigo_hydrosheds")?;
        let demanda: Option<f64> = r.try_get("demanda_futura").ok().flatten();
        let oferta: Option<f64> = r.try_get("oferta_futura").ok().flatten();
        let demand_cls: Option<i16> = r.try_get("demand_cls").ok().flatten();
        let supply_cls: Option<i16> = r.try_get("supply_cls").ok().flatten();
        let bivar_cls: Option<i16> = r.try_get("bivar_cls").ok().flatten();
        let gj_str: Option<String> = r.try_get("gj").ok().flatten();
        let geom = gj_str
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .unwrap_or(Value::Null);

        let bivar_label = format_bivar_label(bivar_cls);
        let (val_json, val_num, val_label): (Value, Option<f64>, String) = match indicator.as_str() {
            "demanda_futura" => (
                json!(demanda),
                demanda,
                demanda
                    .map(|v| format!("{v:.2} (Índice Retiro 2050)"))
                    .unwrap_or_else(|| "Sin dato".into()),
            ),
            "oferta_futura" => (
                json!(oferta),
                oferta,
                oferta
                    .map(|v| format!("{v:.2} (Índice Caudal 2050)"))
                    .unwrap_or_else(|| "Sin dato".into()),
            ),
            "demand_cls" => (
                json!(demand_cls),
                demand_cls.map(|v| v as f64),
                demand_cls
                    .map(|v| format!("Cuartil {v} de Demanda"))
                    .unwrap_or_else(|| "Sin dato".into()),
            ),
            "supply_cls" => (
                json!(supply_cls),
                supply_cls.map(|v| v as f64),
                supply_cls
                    .map(|v| format!("Cuartil {v} de Oferta"))
                    .unwrap_or_else(|| "Sin dato".into()),
            ),
            _ => (json!(bivar_cls), bivar_cls.map(|v| v as f64), bivar_label.clone()),
        };

        if let Some(v) = val_num {
            values.push(v);
        }

        features.push(json!({
            "type": "Feature",
            "id": codigo,
            "geometry": geom,
            "properties": {
                "id": r.try_get::<i64, _>("id").unwrap_or_default(),
                "codigo_hydrosheds": codigo,
                "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
                "nivel": r.try_get::<Option<i16>, _>("nivel").ok().flatten(),
                "demanda_futura": demanda,
                "oferta_futura": oferta,
                "demand_cls": demand_cls,
                "supply_cls": supply_cls,
                "bivar_cls": bivar_cls,
                "bivar_label": bivar_label,
                "value": val_json,
                "value_label": val_label,
                "indicator": indicator,
                "ccpp_count": r.try_get::<i64, _>("ccpp_count").unwrap_or(0),
            }
        }));
    }

    let min_val = values.iter().copied().reduce(f64::min);
    let max_val = values.iter().copied().reduce(f64::max);

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "features": features,
        "total": features.len(),
        "indicator": indicator,
        "available_count": values.len(),
        "min_value": min_val,
        "max_value": max_val,
    })))
}

// ============================================================================
// /api/maps/diagnostic-clusters.geojson
// ============================================================================

async fn diagnostic_clusters_geojson(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Response> {
    let dept = non_empty(q.departamento.as_deref())
        .unwrap_or("AMAZONAS")
        .to_string();

    let extent_row = sqlx::query(
        "SELECT ST_XMin(geometry) AS min_lon, ST_YMin(geometry) AS min_lat, \
         ST_XMax(geometry) AS max_lon, ST_YMax(geometry) AS max_lat \
         FROM core_administrativeunit \
         WHERE level = 'DEPARTMENT' AND LOWER(name) = LOWER($1) AND geometry IS NOT NULL LIMIT 1",
    )
    .bind(&dept)
    .fetch_optional(&state.pool)
    .await?;

    let Some(ext) = extent_row else {
        return Ok(geojson_cached_response(json!({
            "type": "FeatureCollection",
            "features": [],
            "total": 0,
        })));
    };
    let min_lon: f64 = ext.try_get("min_lon")?;
    let min_lat: f64 = ext.try_get("min_lat")?;

    let cp_rows = sqlx::query(
        "SELECT cp.poblacion, ST_X(cp.geometry::geometry) AS lon, ST_Y(cp.geometry::geometry) AS lat, \
         dist.name AS dist_name, pr.name AS prov_name \
         FROM core_centropoblado cp \
         JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit dist ON cp.distrito_id = dist.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         WHERE LOWER(d.name) = LOWER($1) AND cp.geometry IS NOT NULL",
    )
    .bind(&dept)
    .fetch_all(&state.pool)
    .await?;

    let mut params = q.clone();
    params.departamento = Some(dept.clone());
    let mut pqb = QueryBuilder::<Postgres>::new(
        "SELECT p.codigo_inversion, p.nombre, p.costo_actualizado::float8 AS costo_actualizado, \
         p.avance_ejecucion, p.latitud, p.longitud, p.entidad \
         FROM core_investmentproject p WHERE ",
    );
    push_project_filters(&mut pqb, &params, false);
    let proj_rows = pqb.build().fetch_all(&state.pool).await?;

    let hex_radius = 0.10_f64;
    let dx = 3.0_f64.sqrt() * hex_radius;
    let dy = 1.5 * hex_radius;

    struct Bin {
        cps: Vec<(Option<i32>, Option<String>, Option<String>)>,
        projs: Vec<(String, String, Option<f64>, Option<f64>, String)>,
    }

    let mut bins: HashMap<(i64, i64), Bin> = HashMap::new();
    for r in cp_rows {
        let (Ok(gx), Ok(gy)) = (r.try_get::<f64, _>("lon"), r.try_get::<f64, _>("lat")) else {
            continue;
        };
        let row_idx = ((gy - min_lat) / dy) as i64;
        let shift = if row_idx.rem_euclid(2) == 1 { dx / 2.0 } else { 0.0 };
        let col_idx = ((gx - (min_lon + shift)) / dx) as i64;
        bins.entry((row_idx, col_idx))
            .or_insert_with(|| Bin { cps: Vec::new(), projs: Vec::new() })
            .cps
            .push((
                r.try_get("poblacion").ok().flatten(),
                r.try_get("dist_name").ok().flatten(),
                r.try_get("prov_name").ok().flatten(),
            ));
    }

    for r in proj_rows {
        let (Ok(Some(py)), Ok(Some(px))) = (
            r.try_get::<Option<f64>, _>("latitud"),
            r.try_get::<Option<f64>, _>("longitud"),
        ) else {
            continue;
        };
        if py == 0.0 || px == 0.0 {
            continue;
        }
        let row_idx = ((py - min_lat) / dy) as i64;
        let shift = if row_idx.rem_euclid(2) == 1 { dx / 2.0 } else { 0.0 };
        let col_idx = ((px - (min_lon + shift)) / dx) as i64;
        bins.entry((row_idx, col_idx))
            .or_insert_with(|| Bin { cps: Vec::new(), projs: Vec::new() })
            .projs
            .push((
                r.try_get("codigo_inversion").unwrap_or_default(),
                r.try_get("nombre").unwrap_or_default(),
                r.try_get("costo_actualizado").ok().flatten(),
                r.try_get("avance_ejecucion").ok().flatten(),
                r.try_get("entidad").unwrap_or_default(),
            ));
    }

    let dept_prefix: String = dept.chars().take(3).collect::<String>().to_uppercase();
    let mut features = Vec::with_capacity(bins.len());
    for (idx, ((r_idx, c_idx), b)) in bins.into_iter().enumerate() {
        let idx = idx + 1;
        let lat = min_lat + (r_idx as f64) * dy;
        let shift = if r_idx.rem_euclid(2) == 1 { dx / 2.0 } else { 0.0 };
        let lon = min_lon + shift + (c_idx as f64) * dx;
        let cos_lat = lat.to_radians().cos().max(0.01);

        let mut coords = Vec::with_capacity(7);
        for step in 0..6 {
            let angle = std::f64::consts::PI / 3.0 * (step as f64) + std::f64::consts::PI / 6.0;
            let hx = lon + hex_radius * angle.cos() / cos_lat;
            let hy = lat + hex_radius * angle.sin();
            coords.push(vec![
                (hx * 1_000_000.0).round() / 1_000_000.0,
                (hy * 1_000_000.0).round() / 1_000_000.0,
            ]);
        }
        coords.push(coords[0].clone());

        let pobs: Vec<i32> = b.cps.iter().filter_map(|c| c.0).collect();
        let pob_sum = if pobs.is_empty() {
            None
        } else {
            Some(pobs.iter().map(|&p| p as i64).sum::<i64>())
        };
        let ccpp_count = b.cps.len();
        let proj_count = b.projs.len();
        let costos: Vec<f64> = b.projs.iter().filter_map(|p| p.2).collect();
        let proj_monto = if costos.is_empty() {
            None
        } else {
            Some(costos.iter().sum::<f64>())
        };
        let n_obras_sin_costo = b.projs.iter().filter(|p| p.2.is_none()).count();
        let cuis: Vec<&str> = b.projs.iter().take(10).map(|p| p.0.as_str()).collect();

        let ref_distrito = b
            .cps
            .first()
            .and_then(|c| c.1.as_deref())
            .unwrap_or(&dept);
        let ref_provincia = b
            .cps
            .first()
            .and_then(|c| c.2.as_deref())
            .unwrap_or("");

        let fill_color = match ccpp_count {
            0 => "#94a3b8",
            1..=2 => "#cbd5e1",
            3..=5 => "#93c5fd",
            6..=15 => "#3b82f6",
            _ => "#1d4ed8",
        };

        let proj_items: Vec<Value> = b
            .projs
            .iter()
            .take(12)
            .map(|(cui, nombre, costo, avance, entidad)| {
                json!({
                    "cui": cui,
                    "nombre": nombre,
                    "costo": costo,
                    "avance": avance,
                    "entidad": entidad,
                    "ssi_url": format!("https://ofi5.mef.gob.pe/ssi/Ssi/Index?codigo={cui}"),
                })
            })
            .collect();

        let monto_disp = proj_monto
            .map(|m| format!("S/ {:.2}M", m / 1_000_000.0))
            .unwrap_or_else(|| "Sin dato".into());
        let pob_disp = pob_sum
            .map(|p| format!("{p} hab."))
            .unwrap_or_else(|| "Población sin dato".into());
        let monto_diag = match proj_monto {
            Some(m) => format!(" por S/ {:.2}M", m / 1_000_000.0),
            None if proj_count == 0 => String::new(),
            None => " (sin costo informado)".into(),
        };

        features.push(json!({
            "type": "Feature",
            "id": format!("HEX-{idx:03}"),
            "geometry": { "type": "Polygon", "coordinates": [coords] },
            "properties": {
                "hex_id": format!("HEX-{dept_prefix}-{idx:03}"),
                "distrito": ref_distrito,
                "provincia": ref_provincia,
                "departamento": dept,
                "poblacion": pob_sum,
                "ccpp_count": ccpp_count,
                "fill_color": fill_color,
                "inversiones_count": proj_count,
                "inversiones_monto": proj_monto,
                "n_obras_sin_costo": n_obras_sin_costo,
                "inversiones_monto_display": monto_disp,
                "inversiones_cuis": cuis,
                "proyectos": proj_items,
                "kind": "conteo_descriptivo",
                "nota": "Celda descriptiva: no es un puntaje ni una brecha.",
                "diagnostico": format!(
                    "Celda descriptiva HEX-{idx:03} ({ref_distrito}, {ref_provincia}): {ccpp_count} CCPP, {pob_disp}. Registra {proj_count} obras{monto_diag}."
                ),
            }
        }));
    }

    Ok(geojson_cached_response(json!({
        "type": "FeatureCollection",
        "total": features.len(),
        "features": features,
        "departamento": dept,
    })))
}
