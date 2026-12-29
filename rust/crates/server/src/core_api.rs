use crate::contract::{
    build_metric, calculate_service_metric, compute_priority, extract_devengado_info, first_num,
    parse_mef_payload, round1, round2, MetricParams, MissingReason, PriorityInput,
};
use crate::db::{health_check, AppState};
use crate::error::{AppError, AppResult};
use crate::operator::{detect_operator, detect_operator_for_cp, norm_unit_name};
use axum::extract::{Path, Query, State};
use axum::http::header::{CONTENT_DISPOSITION, CONTENT_TYPE};
use axum::http::HeaderValue;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use chrono::{DateTime, NaiveDate, Utc};
use serde::Deserialize;
use serde_json::{json, Map, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::{HashMap, HashSet};

const MAX_PAGE_SIZE: i64 = 100;

pub(crate) const PERU_BBOX_SQL: &str = "p.latitud IS NOT NULL AND p.longitud IS NOT NULL \
    AND p.latitud >= -19.0 AND p.latitud <= 0.5 \
    AND p.longitud >= -82.0 AND p.longitud <= -68.0 \
    AND p.latitud <> 0 AND p.longitud <> 0";

pub(crate) const CIERRE_STATUS_SQL: &str = "(p.estado ILIKE '%CERRAD%' OR p.estado ILIKE '%LIQUID%')";

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/health/", get(health))
        .route("/territorios/departamentos/", get(department_list))
        .route("/territorios/provincias/", get(province_list))
        .route("/centros-poblados/", get(centro_poblado_list))
        .route("/centros-poblados/{codigo_inei}/", get(centro_poblado_detail))
        .route("/centros-poblados/{codigo_inei}/indicadores/", get(centro_poblado_indicators))
        .route("/centros-poblados/{codigo_inei}/prioridad/", get(centro_poblado_priority))
        .route("/centros-poblados/{codigo_inei}/proyectos/", get(centro_poblado_projects))
        .route("/proyectos/", get(project_list))
        .route("/proyectos/resumen/", get(project_summary))
        .route("/proyectos/funciones/", get(project_function_list))
        .route("/proyectos/estados/", get(project_status_list))
        .route("/proyectos/operadores/", get(project_operator_list))
        .route("/proyectos/export.csv", get(project_export_csv))
        .route("/proyectos/{codigo_inversion}/", get(project_detail))
        .route("/proyectos/{codigo_inversion}/ssi/", get(project_ssi_detail))
        .route("/cuencas/", get(cuenca_list))
        .route("/analytics/priorizacion/", get(priorizacion_list))
        .route("/analytics/departamento-resumen/", get(department_summary_analytics))
        .route("/analytics/territorio/", get(territorio_analytics))
        .route("/analytics/territorio-lote/", get(territorio_lote_analytics))
}

#[derive(Debug, Deserialize, Default)]
pub struct PageParams {
    pub limit: Option<String>,
    pub offset: Option<String>,
}

fn parse_page(limit_raw: Option<&str>, offset_raw: Option<&str>, default_limit: i64) -> (i64, i64) {
    let limit = limit_raw
        .and_then(|s| s.parse::<i64>().ok())
        .map(|v| v.clamp(1, MAX_PAGE_SIZE))
        .unwrap_or(default_limit);
    let offset = offset_raw
        .and_then(|s| s.parse::<i64>().ok())
        .map(|v| v.max(0))
        .unwrap_or(0);
    (limit, offset)
}

pub fn non_empty(s: Option<&str>) -> Option<&str> {
    s.map(str::trim).filter(|v| !v.is_empty())
}

#[derive(Debug, Deserialize, Default, Clone)]
pub struct ProjectFilterParams {
    pub search: Option<String>,
    pub departamento: Option<String>,
    pub provincia: Option<String>,
    pub distrito: Option<String>,
    pub nivel: Option<String>,
    pub estado: Option<String>,
    pub funcion: Option<String>,
    pub operador: Option<String>,
    pub cierre: Option<String>,
    pub avance_min: Option<String>,
    pub avance_max: Option<String>,
    pub only_geo: Option<String>,
    pub limit: Option<String>,
    pub offset: Option<String>,
    pub macro_region: Option<String>,
    pub n1: Option<String>,
    pub n1_5: Option<String>,
    pub n2: Option<String>,
    pub nodo: Option<String>,
}

/// Appends `WHERE p.active = true AND ...` filters to a `QueryBuilder` aliasing `core_investmentproject` as `p`.
pub fn push_project_filters<'a>(qb: &mut QueryBuilder<'a, Postgres>, params: &ProjectFilterParams, skip_nivel: bool) {
    qb.push(" p.active = true ");

    if let Some(search) = non_empty(params.search.as_deref()) {
        let pat = format!("%{search}%");
        qb.push(" AND (p.codigo_inversion ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR p.nombre ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR p.entidad ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR p.codigo_snip ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR p.ubigeo ILIKE ");
        qb.push_bind(pat);
        qb.push(") ");
    }

    if let Some(dept) = non_empty(params.departamento.as_deref()) {
        qb.push(" AND LOWER(p.departamento) = LOWER(");
        qb.push_bind(dept.to_string());
        qb.push(") ");
    }
    if let Some(prov) = non_empty(params.provincia.as_deref()) {
        qb.push(" AND LOWER(p.provincia) = LOWER(");
        qb.push_bind(prov.to_string());
        qb.push(") ");
    }
    if let Some(dist) = non_empty(params.distrito.as_deref()) {
        qb.push(" AND LOWER(p.distrito) = LOWER(");
        qb.push_bind(dist.to_string());
        qb.push(") ");
    }
    if !skip_nivel {
        if let Some(nivel) = non_empty(params.nivel.as_deref()) {
            qb.push(" AND LOWER(p.nivel) = LOWER(");
            qb.push_bind(nivel.to_string());
            qb.push(") ");
        }
    }
    if let Some(estado) = non_empty(params.estado.as_deref()) {
        qb.push(" AND LOWER(p.estado) = LOWER(");
        qb.push_bind(estado.to_string());
        qb.push(") ");
    }

    if let Some(func_val) = non_empty(params.funcion.as_deref()) {
        if !func_val.eq_ignore_ascii_case("ALL") {
            qb.push(" AND LOWER(p.funcion) = LOWER(");
            qb.push_bind(func_val.to_string());
            qb.push(") ");
        }
    } else {
        qb.push(
            " AND (LOWER(p.funcion) = 'saneamiento' OR p.nombre ILIKE '%SANEAMIENTO%' OR p.nombre ILIKE '%AGUA POTABLE%' OR p.nombre ILIKE '%AGUA Y SANEAMIENTO%') ",
        );
    }

    if let Some(op) = non_empty(params.operador.as_deref()) {
        match op.to_uppercase().as_str() {
            "EPS" => {
                qb.push(" AND (p.entidad ILIKE '%EPS%' OR p.nombre ILIKE '%EPS%' OR p.entidad ILIKE '%SEDAPAL%' OR p.entidad ILIKE '%SEDAPAR%' OR p.entidad ILIKE '%EMSAPUNO%' OR p.entidad ILIKE '%SEDALIB%' OR p.entidad ILIKE '%SEDA %' OR p.entidad ILIKE '%EMAPA%' OR p.entidad ILIKE '%EMUSAP%' OR p.entidad ILIKE '%EMPRESA PRESTADORA%' OR p.entidad ILIKE '%EMPRESA MUNICIPAL DE AGUA%') ");
            }
            "JASS" => {
                qb.push(" AND (p.nombre ILIKE '%JASS%' OR p.descripcion ILIKE '%JASS%' OR p.nombre ILIKE '%JUNTA ADMINISTRADORA%' OR p.nombre ILIKE '%COMITE DE AGUA%' OR p.nombre ILIKE '%ORGANIZACION COMUNAL%' OR p.nombre ILIKE '%GESTION COMUNAL%') ");
            }
            "ATM" => {
                qb.push(" AND (p.nombre ILIKE '%ATM%' OR p.descripcion ILIKE '%ATM%' OR p.nombre ILIKE '%AREA TECNICA MUNICIPAL%' OR p.nombre ILIKE '%ÁREA TÉCNICA MUNICIPAL%') ");
            }
            "MUNICIPAL" | "MUNICIPALIDAD" => {
                qb.push(" AND p.entidad ILIKE '%MUNICIPALIDAD%' ");
            }
            "NACIONAL" | "MVCS" => {
                qb.push(" AND (LOWER(p.nivel) = 'gn' OR p.entidad ILIKE '%VIVIENDA%' OR p.entidad ILIKE '%MVCS%' OR p.nombre ILIKE '%PNSU%' OR p.nombre ILIKE '%PNSR%') ");
            }
            _ => {}
        }
    }

    if let Some(cierre) = non_empty(params.cierre.as_deref()) {
        match cierre.to_uppercase().as_str() {
            "SI" | "CON_CIERRE" | "CERRADO" => {
                qb.push(" AND ");
                qb.push(CIERRE_STATUS_SQL);
                qb.push(" ");
            }
            "NO" | "SIN_CIERRE" | "EN_EJECUCION" => {
                qb.push(" AND NOT ");
                qb.push(CIERRE_STATUS_SQL);
                qb.push(" ");
            }
            _ => {}
        }
    }

    if let Some(raw_min) = non_empty(params.avance_min.as_deref()) {
        if let Ok(val) = raw_min.replace(',', ".").parse::<f64>() {
            if val.is_finite() {
                qb.push(" AND p.avance_ejecucion >= ");
                qb.push_bind(val);
            }
        }
    }
    if let Some(raw_max) = non_empty(params.avance_max.as_deref()) {
        if let Ok(val) = raw_max.replace(',', ".").parse::<f64>() {
            if val.is_finite() {
                qb.push(" AND p.avance_ejecucion <= ");
                qb.push_bind(val);
            }
        }
    }

    if let Some(only_geo) = non_empty(params.only_geo.as_deref()) {
        if matches!(only_geo.to_lowercase().as_str(), "1" | "true" | "yes" | "on") {
            qb.push(" AND ");
            qb.push(PERU_BBOX_SQL);
            qb.push(" ");
        }
    }
}

// ============================================================================
// /api/health/
// ============================================================================

async fn health(State(state): State<AppState>) -> Result<Json<Value>, AppError> {
    match health_check(&state.pool).await {
        Ok(()) => Ok(Json(json!({ "status": "ok", "database": "ok" }))),
        Err(e) => Err(AppError::ServiceUnavailable(e.to_string())),
    }
}

// ============================================================================
// /api/territorios/departamentos/ & /api/territorios/provincias/
// ============================================================================

async fn department_list(State(state): State<AppState>) -> AppResult<Json<Value>> {
    let rows: Vec<String> = sqlx::query_scalar(
        "SELECT name FROM core_administrativeunit WHERE level = 'DEPARTMENT' ORDER BY name",
    )
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(json!({ "results": rows })))
}

#[derive(Debug, Deserialize, Default)]
struct DeptFilter {
    departamento: Option<String>,
}

async fn province_list(
    State(state): State<AppState>,
    Query(q): Query<DeptFilter>,
) -> AppResult<Json<Value>> {
    let provinces: Vec<String> = if let Some(dept) = non_empty(q.departamento.as_deref()) {
        let mut list: Vec<String> = sqlx::query_scalar(
            "SELECT p.name FROM core_administrativeunit p \
             JOIN core_administrativeunit d ON p.parent_id = d.id \
             WHERE p.level = 'PROVINCE' AND LOWER(d.name) = LOWER($1) \
             ORDER BY p.name",
        )
        .bind(dept)
        .fetch_all(&state.pool)
        .await?;
        if list.is_empty() {
            list = sqlx::query_scalar(
                "SELECT DISTINCT provincia FROM core_investmentproject \
                 WHERE active = true AND LOWER(departamento) = LOWER($1) \
                 AND provincia IS NOT NULL AND provincia <> '' \
                 ORDER BY provincia",
            )
            .bind(dept)
            .fetch_all(&state.pool)
            .await?;
        }
        list
    } else {
        sqlx::query_scalar(
            "SELECT name FROM core_administrativeunit WHERE level = 'PROVINCE' ORDER BY name",
        )
        .fetch_all(&state.pool)
        .await?
    };
    Ok(Json(json!({ "results": provinces })))
}

// ============================================================================
// /api/centros-poblados/
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct CpListParams {
    search: Option<String>,
    departamento: Option<String>,
    provincia: Option<String>,
    distrito: Option<String>,
    tipo: Option<String>,
    with_censo: Option<String>,
    limit: Option<String>,
    offset: Option<String>,
}

fn push_cp_filters<'a>(qb: &mut QueryBuilder<'a, Postgres>, q: &CpListParams) {
    qb.push(" 1=1 ");
    if let Some(search) = non_empty(q.search.as_deref()) {
        let pat = format!("%{search}%");
        qb.push(" AND (cp.nombre ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR cp.codigo_inei ILIKE ");
        qb.push_bind(pat.clone());
        qb.push(" OR cp.ubigeo ILIKE ");
        qb.push_bind(pat);
        qb.push(") ");
    }
    if let Some(dept) = non_empty(q.departamento.as_deref()) {
        qb.push(" AND d.name = ");
        qb.push_bind(dept.to_string());
    }
    if let Some(prov) = non_empty(q.provincia.as_deref()) {
        qb.push(" AND pr.name = ");
        qb.push_bind(prov.to_string());
    }
    if let Some(dist) = non_empty(q.distrito.as_deref()) {
        qb.push(" AND di.name = ");
        qb.push_bind(dist.to_string());
    }
    if let Some(tipo) = non_empty(q.tipo.as_deref()) {
        qb.push(" AND cp.tipo = ");
        qb.push_bind(tipo.to_string());
    }
    if let Some(wc) = non_empty(q.with_censo.as_deref()) {
        if matches!(wc, "1" | "true" | "yes") {
            qb.push(" AND c2017.id IS NOT NULL ");
        }
    }
}

fn build_cp_row_json(r: &sqlx::postgres::PgRow) -> Value {
    let dept_code: Option<String> = r.try_get("dept_code").ok().flatten();
    let dept_name: Option<String> = r.try_get("dept_name").ok().flatten();
    let prov_code: Option<String> = r.try_get("prov_code").ok().flatten();
    let prov_name: Option<String> = r.try_get("prov_name").ok().flatten();
    let dist_code: Option<String> = r.try_get("dist_code").ok().flatten();
    let dist_name: Option<String> = r.try_get("dist_name").ok().flatten();

    let cuenca_id: Option<i64> = r.try_get("cuenca_id").ok().flatten();
    let cuenca_name: Option<String> = r.try_get("cuenca_nombre").ok().flatten();
    let cuenca_bivar: Option<i16> = r.try_get("cuenca_bivar").ok().flatten();
    let cuenca_demand: Option<i16> = r.try_get("cuenca_demand").ok().flatten();
    let cuenca_supply: Option<i16> = r.try_get("cuenca_supply").ok().flatten();

    let cuenca_data = cuenca_id.map(|id| {
        json!({
            "id": id,
            "name": cuenca_name,
            "nombre": cuenca_name,
            "bivar_cls": cuenca_bivar,
            "demand_cls": cuenca_demand,
            "supply_cls": cuenca_supply,
        })
    });

    let cp_nombre: Option<String> = r.try_get("nombre").ok();
    let poblacion: Option<i32> = r.try_get("poblacion").ok().flatten();
    let operador = detect_operator_for_cp(
        cp_nombre.as_deref(),
        poblacion,
        dept_name.as_deref(),
        prov_name.as_deref(),
        dist_name.as_deref(),
    );

    let ubigeo: Option<String> = r.try_get("ubigeo").ok().flatten();
    let geom_source: Option<String> = r.try_get("geometry_source").ok().flatten();

    json!({
        "codigo_inei": r.try_get::<String, _>("codigo_inei").unwrap_or_default(),
        "nombre": cp_nombre.unwrap_or_default(),
        "tipo": r.try_get::<Option<String>, _>("tipo").ok().flatten(),
        "ubigeo": ubigeo.filter(|s| !s.is_empty()),
        "departamento": dept_code.map(|c| json!({ "code": c, "name": dept_name })),
        "provincia": prov_code.map(|c| json!({ "code": c, "name": prov_name })),
        "distrito": dist_code.map(|c| json!({ "code": c, "name": dist_name })),
        "cuenca": cuenca_data,
        "operador": operador,
        "poblacion": poblacion,
        "viviendas": r.try_get::<Option<i32>, _>("viviendas").ok().flatten(),
        "altitud_msnm": r.try_get::<Option<f64>, _>("altitud_msnm").ok().flatten(),
        "fuente": r.try_get::<String, _>("fuente").unwrap_or_default(),
        "anio_referencia": r.try_get::<Option<i16>, _>("anio_referencia").ok().flatten(),
        "latitud": r.try_get::<Option<f64>, _>("lat").ok().flatten(),
        "longitud": r.try_get::<Option<f64>, _>("lon").ok().flatten(),
        "has_geometry": r.try_get::<bool, _>("has_geometry").unwrap_or(false),
        "has_coverage": r.try_get::<bool, _>("has_coverage").unwrap_or(false),
        "geometry_method": r.try_get::<String, _>("geometry_method").unwrap_or_else(|_| "point_only".to_string()),
        "geometry_source": geom_source.filter(|s| !s.is_empty()),
    })
}

async fn centro_poblado_list(
    State(state): State<AppState>,
    Query(q): Query<CpListParams>,
) -> AppResult<Json<Value>> {
    let (limit, offset) = parse_page(q.limit.as_deref(), q.offset.as_deref(), 50);

    let mut count_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*) FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit di ON cp.distrito_id = di.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         WHERE ",
    );
    push_cp_filters(&mut count_qb, &q);
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await?;

    let mut data_qb = QueryBuilder::<Postgres>::new(
        "SELECT cp.codigo_inei, cp.nombre, cp.tipo, cp.ubigeo, cp.poblacion, cp.viviendas, \
         cp.altitud_msnm, cp.fuente, cp.anio_referencia, cp.geometry_method, cp.geometry_source, \
         (cp.geometry IS NOT NULL) AS has_geometry, (cp.coverage IS NOT NULL) AS has_coverage, \
         ST_Y(cp.geometry::geometry) AS lat, ST_X(cp.geometry::geometry) AS lon, \
         d.code AS dept_code, d.name AS dept_name, \
         pr.code AS prov_code, pr.name AS prov_name, \
         di.code AS dist_code, di.name AS dist_name, \
         c.id AS cuenca_id, c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         c.demand_cls AS cuenca_demand, c.supply_cls AS cuenca_supply \
         FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit di ON cp.distrito_id = di.id \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         WHERE ",
    );
    push_cp_filters(&mut data_qb, &q);
    data_qb.push(" ORDER BY cp.nombre, cp.codigo_inei LIMIT ");
    data_qb.push_bind(limit);
    data_qb.push(" OFFSET ");
    data_qb.push_bind(offset);

    let rows = data_qb.build().fetch_all(&state.pool).await?;
    let results: Vec<Value> = rows.iter().map(build_cp_row_json).collect();

    Ok(Json(json!({
        "count": total,
        "offset": offset,
        "limit": limit,
        "results": results,
    })))
}

async fn fetch_censo_dict(pool: &sqlx::PgPool, cp_id: i64) -> AppResult<Option<Value>> {
    let row = sqlx::query(
        "SELECT anio_censo, nivel_geografico, viviendas_ocupantes_presentes, \
         hogares_particulares_ocupantes_presentes, poblacion_censada, \
         viviendas_agua_respuesta, viviendas_continuidad_respuesta, viviendas_saneamiento_respuesta, \
         hogares_nbi_evaluables, personas_25mas_educacion_respuesta, \
         agua_red_publica_pct, agua_red_publica_dentro_pct, agua_red_publica_fuera_pct, \
         agua_pilon_pct, agua_fuera_red_pct, agua_servicio_diario_pct, \
         desague_red_publica_pct, saneamiento_alternativo_pct, sin_disposicion_sanitaria_pct, \
         nbi_poblacion_al_menos_una_pct, nbi_poblacion_dos_o_mas_pct, \
         nbi_poblacion_manzanas, nbi_manzanas_count, \
         nbi_hogares_vivienda_inadecuada_pct, nbi_hogares_hacinamiento_pct, \
         nbi_hogares_saneamiento_pct, nbi_hogares_inasistencia_escolar_pct, \
         nbi_hogares_dependencia_economica_pct, educacion_promedio_anios_25mas, \
         educacion_baja_25mas_pct, distribucion_agua, distribucion_servicio_higienico, \
         fuente, fecha_carga \
         FROM core_centropobladocenso2017 WHERE centro_poblado_id = $1",
    )
    .bind(cp_id)
    .fetch_optional(pool)
    .await?;

    let Some(r) = row else {
        return Ok(None);
    };

    let viv_ocup: Option<i32> = r.try_get("viviendas_ocupantes_presentes").ok().flatten();
    let nbi_1: Option<f64> = r.try_get("nbi_poblacion_al_menos_una_pct").ok().flatten();
    let sin_disp: Option<f64> = r.try_get("sin_disposicion_sanitaria_pct").ok().flatten();
    let fecha_carga: Option<DateTime<Utc>> = r.try_get("fecha_carga").ok().flatten();

    let mut map = Map::new();
    map.insert("anio_censo".into(), json!(r.try_get::<i16, _>("anio_censo").unwrap_or(2017)));
    map.insert("nivel_geografico".into(), json!(r.try_get::<String, _>("nivel_geografico").unwrap_or_default()));
    map.insert("viviendas_ocupantes_presentes".into(), json!(viv_ocup));
    map.insert("viviendas_particulares_ocupadas".into(), json!(viv_ocup));
    map.insert("total_viviendas".into(), json!(viv_ocup));
    map.insert("hogares_particulares_ocupantes_presentes".into(), json!(r.try_get::<Option<i32>, _>("hogares_particulares_ocupantes_presentes").ok().flatten()));
    map.insert("poblacion_censada".into(), json!(r.try_get::<Option<i32>, _>("poblacion_censada").ok().flatten()));
    map.insert("viviendas_agua_respuesta".into(), json!(r.try_get::<Option<i32>, _>("viviendas_agua_respuesta").ok().flatten()));
    map.insert("viviendas_continuidad_respuesta".into(), json!(r.try_get::<Option<i32>, _>("viviendas_continuidad_respuesta").ok().flatten()));
    map.insert("viviendas_saneamiento_respuesta".into(), json!(r.try_get::<Option<i32>, _>("viviendas_saneamiento_respuesta").ok().flatten()));
    map.insert("hogares_nbi_evaluables".into(), json!(r.try_get::<Option<i32>, _>("hogares_nbi_evaluables").ok().flatten()));
    map.insert("personas_25mas_educacion_respuesta".into(), json!(r.try_get::<Option<i32>, _>("personas_25mas_educacion_respuesta").ok().flatten()));
    map.insert("agua_red_publica_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_red_publica_pct").ok().flatten()));
    map.insert("agua_red_publica_dentro_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_red_publica_dentro_pct").ok().flatten()));
    map.insert("agua_red_publica_fuera_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_red_publica_fuera_pct").ok().flatten()));
    map.insert("agua_pilon_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_pilon_pct").ok().flatten()));
    map.insert("agua_fuera_red_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_fuera_red_pct").ok().flatten()));
    map.insert("agua_servicio_diario_pct".into(), json!(r.try_get::<Option<f64>, _>("agua_servicio_diario_pct").ok().flatten()));
    map.insert("desague_red_publica_pct".into(), json!(r.try_get::<Option<f64>, _>("desague_red_publica_pct").ok().flatten()));
    map.insert("saneamiento_alternativo_pct".into(), json!(r.try_get::<Option<f64>, _>("saneamiento_alternativo_pct").ok().flatten()));
    map.insert("sin_disposicion_sanitaria_pct".into(), json!(sin_disp));

    if nbi_1.is_none() && sin_disp.is_some() {
        map.insert("nbi_poblacion_al_menos_una_pct".into(), json!(sin_disp));
        map.insert("nbi_fuente".into(), json!("sin_disposicion_sanitaria_pct"));
    } else {
        map.insert("nbi_poblacion_al_menos_una_pct".into(), json!(nbi_1));
    }
    map.insert("nbi_poblacion_dos_o_mas_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_poblacion_dos_o_mas_pct").ok().flatten()));
    map.insert("nbi_poblacion_manzanas".into(), json!(r.try_get::<Option<i64>, _>("nbi_poblacion_manzanas").ok().flatten()));
    map.insert("nbi_manzanas_count".into(), json!(r.try_get::<Option<i32>, _>("nbi_manzanas_count").ok().flatten()));
    map.insert("nbi_hogares_vivienda_inadecuada_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_hogares_vivienda_inadecuada_pct").ok().flatten()));
    map.insert("nbi_hogares_hacinamiento_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_hogares_hacinamiento_pct").ok().flatten()));
    map.insert("nbi_hogares_saneamiento_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_hogares_saneamiento_pct").ok().flatten()));
    map.insert("nbi_hogares_inasistencia_escolar_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_hogares_inasistencia_escolar_pct").ok().flatten()));
    map.insert("nbi_hogares_dependencia_economica_pct".into(), json!(r.try_get::<Option<f64>, _>("nbi_hogares_dependencia_economica_pct").ok().flatten()));
    map.insert("educacion_promedio_anios_25mas".into(), json!(r.try_get::<Option<f64>, _>("educacion_promedio_anios_25mas").ok().flatten()));
    map.insert("educacion_baja_25mas_pct".into(), json!(r.try_get::<Option<f64>, _>("educacion_baja_25mas_pct").ok().flatten()));
    map.insert("distribucion_agua".into(), r.try_get::<Value, _>("distribucion_agua").unwrap_or_else(|_| json!({})));
    map.insert("distribucion_servicio_higienico".into(), r.try_get::<Value, _>("distribucion_servicio_higienico").unwrap_or_else(|_| json!({})));
    map.insert("fuente".into(), json!(r.try_get::<String, _>("fuente").unwrap_or_default()));
    map.insert("fecha_carga".into(), json!(fecha_carga.map(|d| d.to_rfc3339())));

    Ok(Some(Value::Object(map)))
}

async fn centro_poblado_detail(
    State(state): State<AppState>,
    Path(codigo_inei): Path<String>,
) -> AppResult<Json<Value>> {
    let row = sqlx::query(
        "SELECT cp.id, cp.codigo_inei, cp.nombre, cp.tipo, cp.ubigeo, cp.poblacion, cp.viviendas, \
         cp.altitud_msnm, cp.fuente, cp.anio_referencia, cp.geometry_method, cp.geometry_source, \
         (cp.geometry IS NOT NULL) AS has_geometry, (cp.coverage IS NOT NULL) AS has_coverage, \
         ST_Y(cp.geometry::geometry) AS lat, ST_X(cp.geometry::geometry) AS lon, \
         ST_AsGeoJSON(cp.coverage) AS coverage_geojson, \
         d.code AS dept_code, d.name AS dept_name, \
         pr.code AS prov_code, pr.name AS prov_name, \
         di.code AS dist_code, di.name AS dist_name, \
         c.id AS cuenca_id, c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         c.demand_cls AS cuenca_demand, c.supply_cls AS cuenca_supply \
         FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit di ON cp.distrito_id = di.id \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id \
         WHERE cp.codigo_inei = $1",
    )
    .bind(&codigo_inei)
    .fetch_optional(&state.pool)
    .await?
    .ok_or_else(|| AppError::NotFound(format!("Centro poblado '{codigo_inei}' not found")))?;

    let cp_id: i64 = row.try_get("id")?;
    let mut data = build_cp_row_json(&row);
    let obj = data.as_object_mut().expect("object");

    let censo = fetch_censo_dict(&state.pool, cp_id).await?;
    obj.insert("censo_2017".into(), censo.unwrap_or(Value::Null));

    // Indicators
    let ind_rows = sqlx::query(
        "SELECT it.code, it.name, it.unit, iv.mean_value, iv.date \
         FROM catalog_indicatorvalue iv \
         JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
         WHERE iv.centro_poblado_id = $1",
    )
    .bind(cp_id)
    .fetch_all(&state.pool)
    .await?;

    let mut indicators = Map::new();
    for ir in ind_rows {
        let code: String = ir.try_get("code")?;
        let d: Option<NaiveDate> = ir.try_get("date").ok().flatten();
        indicators.insert(
            code,
            json!({
                "value": ir.try_get::<Option<f64>, _>("mean_value").ok().flatten(),
                "name": ir.try_get::<String, _>("name").unwrap_or_default(),
                "unit": ir.try_get::<String, _>("unit").unwrap_or_default(),
                "date": d.map(|v| v.to_string()),
            }),
        );
    }
    obj.insert("indicators".into(), Value::Object(indicators));

    let cov_str: Option<String> = row.try_get("coverage_geojson").ok().flatten();
    let cov_val = cov_str
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
        .unwrap_or(Value::Null);
    obj.insert("coverage_geojson".into(), cov_val);

    // Vinculos
    let link_rows = sqlx::query(
        "SELECT p.codigo_inversion, p.nombre, p.costo_actualizado::float8 AS costo_actualizado, \
         p.estado, pcp.relation_type, pcp.confidence, pcp.distance_m \
         FROM core_projectcentropoblado pcp \
         JOIN core_investmentproject p ON pcp.project_id = p.id \
         WHERE pcp.centro_poblado_id = $1 AND p.active = true \
         ORDER BY p.codigo_inversion",
    )
    .bind(cp_id)
    .fetch_all(&state.pool)
    .await?;

    let vinculos: Vec<Value> = link_rows
        .iter()
        .map(|lr| {
            let cui: String = lr.try_get("codigo_inversion").unwrap_or_default();
            let nombre: String = lr.try_get("nombre").unwrap_or_default();
            let rel_type: String = lr.try_get("relation_type").unwrap_or_default();
            let (nivel, etiqueta) = match rel_type.as_str() {
                "PROXIMIDAD" | "GEOINVIERTE_PROXIMIDAD" => ("C", "cercano al punto de la obra, no confirmado"),
                "AREA_INFLUENCIA" => ("D", "solo se sabe que la obra está en el mismo distrito"),
                "BENEFICIARIO_EXPLICITO" => ("A", "mencionado en la ficha del proyecto"),
                _ => ("D", "vínculo no confirmado"),
            };
            json!({
                "codigo": cui,
                "cui": cui,
                "codigo_inversion": cui,
                "nombre": nombre,
                "nombre_obra": nombre,
                "costo_actualizado": lr.try_get::<Option<f64>, _>("costo_actualizado").ok().flatten(),
                "estado": lr.try_get::<String, _>("estado").unwrap_or_default(),
                "relation_type": rel_type,
                "confidence": lr.try_get::<Option<f64>, _>("confidence").ok().flatten(),
                "distance_m": lr.try_get::<Option<f64>, _>("distance_m").ok().flatten(),
                "nivel_evidencia": nivel,
                "etiqueta": etiqueta,
                "etiqueta_evidencia": etiqueta,
            })
        })
        .collect();
    obj.insert("vinculos".into(), Value::Array(vinculos));

    // T2 assignment
    let t2_row = sqlx::query(
        "SELECT a.n1_id, a.n1_5_id, a.n2_id, a.hoja_id, a.categoria, a.metodo, a.distancia_m \
         FROM t2_ccpp_asignacion a \
         JOIN t2_version v ON a.version_id = v.id \
         WHERE a.ccpp_id = $1 \
         ORDER BY v.creado_en DESC \
         LIMIT 1",
    )
    .bind(&codigo_inei)
    .fetch_optional(&state.pool)
    .await?;

    if let Some(tr) = t2_row {
        let n1: Option<String> = tr.try_get("n1_id").ok().flatten();
        let n1_5: Option<String> = tr.try_get("n1_5_id").ok().flatten();
        let n2: Option<String> = tr.try_get("n2_id").ok().flatten();
        obj.insert(
            "t2_assignment".into(),
            json!({
                "n1_id": n1,
                "n1_5_id": n1_5,
                "n2_id": n2,
                "hoja_id": tr.try_get::<Option<String>, _>("hoja_id").ok().flatten(),
                "categoria": tr.try_get::<Option<String>, _>("categoria").ok().flatten(),
                "metodo": tr.try_get::<Option<String>, _>("metodo").ok().flatten(),
                "distancia_m": tr.try_get::<Option<f64>, _>("distancia_m").ok().flatten(),
            }),
        );
        obj.insert("n1_id".into(), json!(n1));
        obj.insert("n1_5_id".into(), json!(n1_5));
        obj.insert("n2_id".into(), json!(n2));
    } else {
        obj.insert("t2_assignment".into(), Value::Null);
        obj.insert("n1_id".into(), Value::Null);
        obj.insert("n1_5_id".into(), Value::Null);
        obj.insert("n2_id".into(), Value::Null);
    }

    Ok(Json(data))
}

#[derive(Debug, Deserialize, Default)]
struct CpIndicatorsParams {
    code: Option<String>,
    date_from: Option<String>,
    from: Option<String>,
    date_to: Option<String>,
    to: Option<String>,
    limit: Option<String>,
    offset: Option<String>,
}

async fn centro_poblado_indicators(
    State(state): State<AppState>,
    Path(codigo_inei): Path<String>,
    Query(q): Query<CpIndicatorsParams>,
) -> AppResult<Json<Value>> {
    let cp_id: i64 = sqlx::query_scalar("SELECT id FROM core_centropoblado WHERE codigo_inei = $1")
        .bind(&codigo_inei)
        .fetch_optional(&state.pool)
        .await?
        .ok_or_else(|| AppError::NotFound(format!("Centro poblado '{codigo_inei}' not found")))?;

    let mut parsed_from: Option<NaiveDate> = None;
    if let Some(raw) = non_empty(q.date_from.as_deref().or(q.from.as_deref())) {
        parsed_from = Some(
            NaiveDate::parse_from_str(raw, "%Y-%m-%d")
                .map_err(|_| AppError::BadRequest("Invalid date format. Use YYYY-MM-DD.".into()))?,
        );
    }
    let mut parsed_to: Option<NaiveDate> = None;
    if let Some(raw) = non_empty(q.date_to.as_deref().or(q.to.as_deref())) {
        parsed_to = Some(
            NaiveDate::parse_from_str(raw, "%Y-%m-%d")
                .map_err(|_| AppError::BadRequest("Invalid date format. Use YYYY-MM-DD.".into()))?,
        );
    }

    let (limit, offset) = parse_page(q.limit.as_deref(), q.offset.as_deref(), 100);

    let mut count_qb = QueryBuilder::<Postgres>::new(
        "SELECT COUNT(*) FROM catalog_indicatorvalue iv \
         JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
         WHERE iv.centro_poblado_id = ",
    );
    count_qb.push_bind(cp_id);
    if let Some(code) = non_empty(q.code.as_deref()) {
        count_qb.push(" AND it.code = ");
        count_qb.push_bind(code.to_lowercase());
    }
    if let Some(d) = parsed_from {
        count_qb.push(" AND iv.date >= ");
        count_qb.push_bind(d);
    }
    if let Some(d) = parsed_to {
        count_qb.push(" AND iv.date <= ");
        count_qb.push_bind(d);
    }
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await?;

    let mut data_qb = QueryBuilder::<Postgres>::new(
        "SELECT it.code, it.name, it.source, it.unit, iv.date, iv.aggregation_scope, \
         iv.mean_value, iv.median_value, iv.min_value, iv.max_value, iv.std_value, \
         iv.sample_count, iv.quality_flag, iv.confidence, sa.storage_uri \
         FROM catalog_indicatorvalue iv \
         JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
         LEFT JOIN catalog_sourceasset sa ON iv.source_asset_id = sa.id \
         WHERE iv.centro_poblado_id = ",
    );
    data_qb.push_bind(cp_id);
    if let Some(code) = non_empty(q.code.as_deref()) {
        data_qb.push(" AND it.code = ");
        data_qb.push_bind(code.to_lowercase());
    }
    if let Some(d) = parsed_from {
        data_qb.push(" AND iv.date >= ");
        data_qb.push_bind(d);
    }
    if let Some(d) = parsed_to {
        data_qb.push(" AND iv.date <= ");
        data_qb.push_bind(d);
    }
    data_qb.push(" ORDER BY iv.date DESC, it.code ASC LIMIT ");
    data_qb.push_bind(limit);
    data_qb.push(" OFFSET ");
    data_qb.push_bind(offset);

    let rows = data_qb.build().fetch_all(&state.pool).await?;
    let indicators: Vec<Value> = rows
        .iter()
        .map(|r| {
            let d: NaiveDate = r.try_get("date").unwrap_or_default();
            let qf: Option<String> = r.try_get("quality_flag").ok().flatten();
            json!({
                "code": r.try_get::<String, _>("code").unwrap_or_default(),
                "name": r.try_get::<String, _>("name").unwrap_or_default(),
                "source": r.try_get::<String, _>("source").unwrap_or_default(),
                "unit": r.try_get::<String, _>("unit").unwrap_or_default(),
                "date": d.to_string(),
                "aggregation_scope": r.try_get::<String, _>("aggregation_scope").unwrap_or_default(),
                "mean_value": r.try_get::<Option<f64>, _>("mean_value").ok().flatten(),
                "median_value": r.try_get::<Option<f64>, _>("median_value").ok().flatten(),
                "min_value": r.try_get::<Option<f64>, _>("min_value").ok().flatten(),
                "max_value": r.try_get::<Option<f64>, _>("max_value").ok().flatten(),
                "std_value": r.try_get::<Option<f64>, _>("std_value").ok().flatten(),
                "sample_count": r.try_get::<Option<i32>, _>("sample_count").ok().flatten(),
                "quality_flag": qf.filter(|s| !s.is_empty()),
                "confidence": r.try_get::<Option<f64>, _>("confidence").ok().flatten(),
                "source_asset": r.try_get::<Option<String>, _>("storage_uri").ok().flatten(),
            })
        })
        .collect();

    let censo = fetch_censo_dict(&state.pool, cp_id).await?;
    Ok(Json(json!({
        "codigo_inei": codigo_inei,
        "censo_2017": censo,
        "count": total,
        "offset": offset,
        "limit": limit,
        "indicators": indicators,
    })))
}

async fn centro_poblado_priority(
    State(state): State<AppState>,
    Path(codigo_inei): Path<String>,
) -> AppResult<Json<Value>> {
    let row = sqlx::query(
        "SELECT cp.id, c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         (c2017.id IS NOT NULL) AS has_censo, \
         c2017.agua_red_publica_pct, c2017.desague_red_publica_pct, \
         c2017.nbi_poblacion_al_menos_una_pct, c2017.sin_disposicion_sanitaria_pct, \
         c2017.educacion_baja_25mas_pct, \
         (SELECT COUNT(*) FROM core_projectcentropoblado pcp \
          JOIN core_investmentproject p ON pcp.project_id = p.id \
          WHERE pcp.centro_poblado_id = cp.id AND p.active = true) AS active_projects \
         FROM core_centropoblado cp \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id \
         LEFT JOIN core_centropobladocenso2017 c2017 ON c2017.centro_poblado_id = cp.id \
         WHERE cp.codigo_inei = $1",
    )
    .bind(&codigo_inei)
    .fetch_optional(&state.pool)
    .await?
    .ok_or_else(|| AppError::NotFound(format!("Centro poblado '{codigo_inei}' not found")))?;

    let input = PriorityInput {
        agua_red_publica_pct: row.try_get("agua_red_publica_pct").ok().flatten(),
        desague_red_publica_pct: row.try_get("desague_red_publica_pct").ok().flatten(),
        nbi_poblacion_al_menos_una_pct: row.try_get("nbi_poblacion_al_menos_una_pct").ok().flatten(),
        sin_disposicion_sanitaria_pct: row.try_get("sin_disposicion_sanitaria_pct").ok().flatten(),
        educacion_baja_25mas_pct: row.try_get("educacion_baja_25mas_pct").ok().flatten(),
        has_censo: row.try_get("has_censo").unwrap_or(false),
        cuenca_nombre: row.try_get("cuenca_nombre").ok().flatten(),
        cuenca_bivar_cls: row.try_get("cuenca_bivar").ok().flatten(),
        active_projects: row.try_get("active_projects").unwrap_or(0),
    };

    let mut out = compute_priority(&input);
    out.as_object_mut()
        .expect("obj")
        .insert("codigo_inei".into(), json!(codigo_inei));
    Ok(Json(out))
}

async fn centro_poblado_projects(
    State(state): State<AppState>,
    Path(codigo_inei): Path<String>,
) -> AppResult<Json<Value>> {
    let cp_id: i64 = sqlx::query_scalar("SELECT id FROM core_centropoblado WHERE codigo_inei = $1")
        .bind(&codigo_inei)
        .fetch_optional(&state.pool)
        .await?
        .ok_or_else(|| AppError::NotFound(format!("Centro poblado '{codigo_inei}' not found")))?;

    let rows = sqlx::query(
        "SELECT p.codigo_inversion, p.nombre, p.estado, p.departamento, p.provincia, p.distrito, \
         p.costo_actualizado::text AS costo_actualizado, p.avance_ejecucion, p.nivel, p.funcion \
         FROM core_projectcentropoblado pcp \
         JOIN core_investmentproject p ON pcp.project_id = p.id \
         WHERE pcp.centro_poblado_id = $1 AND p.active = true \
         ORDER BY p.codigo_inversion",
    )
    .bind(cp_id)
    .fetch_all(&state.pool)
    .await?;

    let results: Vec<Value> = rows
        .iter()
        .map(|r| {
            json!({
                "codigo_inversion": r.try_get::<String, _>("codigo_inversion").unwrap_or_default(),
                "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
                "estado": r.try_get::<String, _>("estado").unwrap_or_default(),
                "departamento": r.try_get::<String, _>("departamento").unwrap_or_default(),
                "provincia": r.try_get::<String, _>("provincia").unwrap_or_default(),
                "distrito": r.try_get::<String, _>("distrito").unwrap_or_default(),
                "costo_actualizado": r.try_get::<Option<String>, _>("costo_actualizado").ok().flatten(),
                "avance_ejecucion": r.try_get::<Option<f64>, _>("avance_ejecucion").ok().flatten(),
                "nivel": r.try_get::<String, _>("nivel").unwrap_or_default(),
                "funcion": r.try_get::<String, _>("funcion").unwrap_or_default(),
            })
        })
        .collect();

    Ok(Json(json!({
        "codigo_inei": codigo_inei,
        "count": results.len(),
        "results": results,
    })))
}

// ============================================================================
// /api/proyectos/
// ============================================================================

fn build_project_json(r: &sqlx::postgres::PgRow) -> Value {
    let raw_val: Value = r.try_get("raw_payload").unwrap_or_else(|_| json!({}));
    let raw = raw_val.as_object().cloned().unwrap_or_default();

    let codigo_inversion: String = r.try_get("codigo_inversion").unwrap_or_default();
    let codigo_snip: String = r.try_get("codigo_snip").unwrap_or_default();
    let nombre: String = r.try_get("nombre").unwrap_or_default();
    let descripcion_col: String = r.try_get("descripcion").unwrap_or_default();
    let nivel: String = r.try_get("nivel").unwrap_or_default();
    let entidad: String = r.try_get("entidad").unwrap_or_default();
    let funcion: String = r.try_get("funcion").unwrap_or_default();
    let sector: String = r.try_get("sector").unwrap_or_default();
    let subsector: String = r.try_get("subsector").unwrap_or_default();
    let tipo_int_col: String = r.try_get("tipo_intervencion").unwrap_or_default();
    let estado: String = r.try_get("estado").unwrap_or_default();
    let departamento: String = r.try_get("departamento").unwrap_or_default();
    let provincia: String = r.try_get("provincia").unwrap_or_default();
    let distrito: String = r.try_get("distrito").unwrap_or_default();
    let ubigeo: String = r.try_get("ubigeo").unwrap_or_default();
    let latitud: Option<f64> = r.try_get("latitud").ok().flatten();
    let longitud: Option<f64> = r.try_get("longitud").ok().flatten();
    let pim_col: Option<f64> = r.try_get("presupuesto_planificado_f").ok().flatten();
    let ejec_col: Option<f64> = r.try_get("presupuesto_ejecutado_f").ok().flatten();
    let pim_str: Option<String> = r.try_get("presupuesto_planificado").ok().flatten();
    let ejec_str: Option<String> = r.try_get("presupuesto_ejecutado").ok().flatten();
    let costo_str: Option<String> = r.try_get("costo_actualizado").ok().flatten();
    let costo_f: Option<f64> = r.try_get("costo_actualizado_f").ok().flatten();
    let avance_ejecucion: Option<f64> = r.try_get("avance_ejecucion").ok().flatten();
    let active: bool = r.try_get("active").unwrap_or(true);
    let last_seen_at: Option<DateTime<Utc>> = r.try_get("last_seen_at").ok().flatten();

    let operator_info = detect_operator(
        &entidad,
        &nombre,
        &descripcion_col,
        &departamento,
        &provincia,
        &distrito,
        &nivel,
        &raw,
    );
    let op_obj = operator_info.as_object();
    let cat = op_obj.and_then(|o| o.get("category")).and_then(|v| v.as_str());
    let tp = op_obj.and_then(|o| o.get("tipo_prestador")).and_then(|v| v.as_str());
    let es_eps = cat == Some("EPS") || tp == Some("EPS");
    let operador_display = op_obj
        .and_then(|o| o.get("nombre_prestador").or_else(|| o.get("label")))
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .unwrap_or_else(|| {
            if entidad.is_empty() {
                "Prestador Municipal".to_string()
            } else {
                entidad.clone()
            }
        });

    let est_up = estado.to_uppercase();
    let cierre_meta = raw
        .get("CIERRE_REGISTRADO")
        .and_then(|v| v.as_str().map(str::to_string))
        .or_else(|| raw.get("INFORME_CIERRE").and_then(|v| v.as_str().map(str::to_string)))
        .or_else(|| {
            if est_up.contains("CERRAD") || est_up.contains("LIQUID") {
                Some("CERRADO".to_string())
            } else {
                None
            }
        })
        .unwrap_or_else(|| {
            let has_f9 = matches!(raw.get("TIENE_F9"), Some(Value::Bool(true)))
                || matches!(raw.get("TIENE_F9"), Some(Value::String(s)) if s == "SI" || s == "SÍ")
                || raw.get("FEC_REG_F9").is_some_and(|v| !v.is_null());
            if has_f9 {
                "TIENE F9".to_string()
            } else {
                "SIN CIERRE".to_string()
            }
        });

    let avance_estado = match avance_ejecucion {
        None => "SIN_DATO",
        Some(a) if !(0.0..=100.0).contains(&a) => "DATO_DUDOSO",
        Some(_) => "OK",
    };

    let dev_info = extract_devengado_info(costo_f, ejec_col, &raw);
    let mut mef_data = parse_mef_payload(&raw);

    let pim_out = pim_str.or_else(|| {
        if pim_col.is_none() {
            first_num(&raw, &["PIM_ANIO_ACTUAL", "PIM_ANUAL", "PIM_TOTAL"]).map(|f| f.to_string())
        } else {
            None
        }
    });
    let ejec_out = ejec_str.or_else(|| dev_info.devengado_acumulado.map(|f| f.to_string()));
    let tipo_int = if !tipo_int_col.is_empty() {
        Some(tipo_int_col)
    } else {
        raw.get("TIPO_INVERSION")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_string)
    };
    let desc = if !descripcion_col.is_empty() {
        descripcion_col
    } else {
        raw.get("ALTERNATIVA")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .unwrap_or("")
            .to_string()
    };

    mef_data.insert("devengado_acumulado".into(), json!(dev_info.devengado_acumulado));
    mef_data.insert("devengado_acumulado_fuente".into(), json!(dev_info.devengado_acumulado_fuente));
    mef_data.insert("avance_financiero_calculado".into(), dev_info.avance_financiero_calculado);
    mef_data.insert("meses_desde_ultimo_devengado".into(), json!(dev_info.meses_desde_ultimo_devengado));
    mef_data.insert("avance_estado".into(), json!(avance_estado));

    let opt_str = |s: String| if s.is_empty() { None } else { Some(s) };

    json!({
        "id": r.try_get::<i64, _>("id").unwrap_or_default(),
        "codigo_inversion": codigo_inversion,
        "codigo_snip": opt_str(codigo_snip),
        "nombre": nombre,
        "descripcion": desc,
        "nivel": opt_str(nivel),
        "entidad": opt_str(entidad),
        "funcion": opt_str(funcion),
        "sector": opt_str(sector),
        "subsector": opt_str(subsector),
        "tipo_intervencion": tipo_int,
        "estado": opt_str(estado),
        "departamento": opt_str(departamento),
        "provincia": opt_str(provincia),
        "distrito": opt_str(distrito),
        "ubigeo": opt_str(ubigeo),
        "latitud": latitud,
        "longitud": longitud,
        "presupuesto_planificado": pim_out,
        "presupuesto_ejecutado": ejec_out,
        "pim_anio_actual": mef_data.get("pim_anio_actual").cloned().unwrap_or(Value::Null),
        "pia_anio_actual": mef_data.get("pia_anio_actual").cloned().unwrap_or(Value::Null),
        "certificado_anio_actual": mef_data.get("certificado_anio_actual").cloned().unwrap_or(Value::Null),
        "saldo_ejecutar": mef_data.get("saldo_ejecutar").cloned().unwrap_or(Value::Null),
        "fechas": mef_data.get("fechas").cloned().unwrap_or(Value::Null),
        "costo_actualizado": costo_str,
        "avance_ejecucion": avance_ejecucion,
        "porcentaje_ejecucion_financiera": avance_ejecucion,
        "avance_estado": avance_estado,
        "mef": Value::Object(mef_data),
        "active": active,
        "last_seen_at": last_seen_at.map(|d| d.to_rfc3339()),
        "ssi_url": format!("https://ofi5.mef.gob.pe/ssi/Ssi/Index?codigo={}", r.try_get::<String, _>("codigo_inversion").unwrap_or_default()),
        "operador": operator_info,
        "operador_display": operador_display,
        "tipo_prestador": op_obj.and_then(|o| o.get("tipo_prestador")).cloned().unwrap_or(Value::Null),
        "nombre_prestador": op_obj.and_then(|o| o.get("nombre_prestador")).cloned().unwrap_or(Value::Null),
        "subprograma_mef": op_obj.and_then(|o| o.get("subprograma_mef")).cloned().unwrap_or(Value::Null),
        "tipologia_mef": op_obj.and_then(|o| o.get("tipologia_mef")).cloned().unwrap_or(Value::Null),
        "servicio_mef": op_obj.and_then(|o| o.get("servicio_mef")).cloned().unwrap_or(Value::Null),
        "entidad_ejecutora_mef": op_obj.and_then(|o| o.get("entidad_ejecutora")).cloned().unwrap_or(Value::Null),
        "unidad_formuladora_mef": op_obj.and_then(|o| o.get("unidad_formuladora")).cloned().unwrap_or(Value::Null),
        "modalidad_mef": op_obj.and_then(|o| o.get("modalidad_ejecucion")).cloned().unwrap_or(Value::Null),
        "fuente_oym": op_obj.and_then(|o| o.get("fuente_oym")).cloned().unwrap_or(Value::Null),
        "es_eps": es_eps,
        "registro_cierre": cierre_meta,
        "raw_payload": raw_val,
    })
}

const PROJECT_SELECT_COLS: &str = "p.id, p.codigo_inversion, p.codigo_snip, p.nombre, p.descripcion, \
    p.nivel, p.entidad, p.funcion, p.sector, p.subsector, p.tipo_intervencion, p.estado, \
    p.departamento, p.provincia, p.distrito, p.ubigeo, p.latitud, p.longitud, \
    p.presupuesto_planificado::text AS presupuesto_planificado, \
    p.presupuesto_planificado::float8 AS presupuesto_planificado_f, \
    p.presupuesto_ejecutado::text AS presupuesto_ejecutado, \
    p.presupuesto_ejecutado::float8 AS presupuesto_ejecutado_f, \
    p.costo_actualizado::text AS costo_actualizado, \
    p.costo_actualizado::float8 AS costo_actualizado_f, \
    p.avance_ejecucion, p.active, p.last_seen_at, p.raw_payload";

async fn project_list(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Json<Value>> {
    let (limit, offset) = parse_page(q.limit.as_deref(), q.offset.as_deref(), 50);

    let mut count_qb = QueryBuilder::<Postgres>::new("SELECT COUNT(*) FROM core_investmentproject p WHERE ");
    push_project_filters(&mut count_qb, &q, false);
    let total: i64 = count_qb.build_query_scalar().fetch_one(&state.pool).await?;

    let mut data_qb = QueryBuilder::<Postgres>::new(format!("SELECT {PROJECT_SELECT_COLS} FROM core_investmentproject p WHERE "));
    push_project_filters(&mut data_qb, &q, false);
    data_qb.push(" ORDER BY p.codigo_inversion LIMIT ");
    data_qb.push_bind(limit);
    data_qb.push(" OFFSET ");
    data_qb.push_bind(offset);

    let rows = data_qb.build().fetch_all(&state.pool).await?;
    let results: Vec<Value> = rows.iter().map(build_project_json).collect();

    Ok(Json(json!({
        "count": total,
        "offset": offset,
        "limit": limit,
        "results": results,
    })))
}

async fn project_summary(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Json<Value>> {
    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "SELECT \
         COUNT(*) AS total, \
         COUNT(*) FILTER (WHERE LOWER(p.nivel) = 'gl') AS local, \
         COUNT(*) FILTER (WHERE LOWER(p.nivel) = 'gr') AS regional, \
         COUNT(*) FILTER (WHERE LOWER(p.nivel) = 'gn') AS national, \
         COUNT(*) FILTER (WHERE \
             p.entidad ILIKE '%EPS%' OR p.nombre ILIKE '%EPS%' OR p.entidad ILIKE '%SEDAPAL%' \
             OR p.entidad ILIKE '%SEDAPAR%' OR p.entidad ILIKE '%EMSAPUNO%' OR p.entidad ILIKE '%SEDALIB%' \
             OR p.entidad ILIKE '%SEDA %' OR p.entidad ILIKE '%EMAPA%' OR p.entidad ILIKE '%EMUSAP%' \
             OR p.entidad ILIKE '%EMPRESA PRESTADORA%' OR p.entidad ILIKE '%OTASS%' OR p.entidad ILIKE '%PNSU%' \
             OR p.nombre ILIKE '%URBANO%' OR p.descripcion ILIKE '%URBANO%'\
         ) AS eps_count, \
         COUNT(*) FILTER (WHERE \
             p.nombre ILIKE '%JASS%' OR p.descripcion ILIKE '%JASS%' OR p.nombre ILIKE '%JUNTA ADMINISTRADORA%' \
             OR p.nombre ILIKE '%COMITE DE AGUA%' OR p.nombre ILIKE '%COMITÉ DE AGUA%' \
             OR p.nombre ILIKE '%ORGANIZACION COMUNAL%' OR p.descripcion ILIKE '%ORGANIZACION COMUNAL%' \
             OR p.nombre ILIKE '%ORGANIZACIÓN COMUNAL%' OR p.descripcion ILIKE '%ORGANIZACIÓN COMUNAL%' \
             OR p.nombre ILIKE '%CASERIO%' OR p.nombre ILIKE '%CASERÍO%' OR p.nombre ILIKE '%ANEXO%' \
             OR p.nombre ILIKE '%CCPP%' OR p.nombre ILIKE '%CENTRO POBLADO%' OR p.nombre ILIKE '%SECTOR RURAL%' \
             OR p.nombre ILIKE '%UBS%' OR p.nombre ILIKE '%LETRINA%' OR p.nombre ILIKE '%COMUNIDAD%' \
             OR p.nombre ILIKE '%AYLLU%' OR p.nombre ILIKE '%RURAL%' OR p.descripcion ILIKE '%RURAL%' \
             OR p.entidad ILIKE '%PNSR%'\
         ) AS jass_count, \
         COUNT(*) FILTER (WHERE {CIERRE_STATUS_SQL}) AS cierre_count, \
         COUNT(*) FILTER (WHERE {PERU_BBOX_SQL}) AS con_coordenadas, \
         SUM(p.costo_actualizado)::text AS costo_total \
         FROM core_investmentproject p WHERE ",
    ));
    push_project_filters(&mut qb, &q, false);

    let r = qb.build().fetch_one(&state.pool).await?;
    let costo_total: Option<String> = r.try_get("costo_total").ok().flatten();

    Ok(Json(json!({
        "total": r.try_get::<i64, _>("total").unwrap_or(0),
        "local": r.try_get::<i64, _>("local").unwrap_or(0),
        "regional": r.try_get::<i64, _>("regional").unwrap_or(0),
        "national": r.try_get::<i64, _>("national").unwrap_or(0),
        "eps_count": r.try_get::<i64, _>("eps_count").unwrap_or(0),
        "jass_count": r.try_get::<i64, _>("jass_count").unwrap_or(0),
        "cierre_count": r.try_get::<i64, _>("cierre_count").unwrap_or(0),
        "con_coordenadas": r.try_get::<i64, _>("con_coordenadas").unwrap_or(0),
        "costo_total": costo_total.unwrap_or_else(|| "0".to_string()),
    })))
}

async fn project_function_list(State(state): State<AppState>) -> AppResult<Json<Value>> {
    let rows: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT funcion FROM core_investmentproject \
         WHERE active = true AND funcion IS NOT NULL AND funcion <> '' ORDER BY funcion",
    )
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(json!({ "results": rows })))
}

async fn project_status_list(State(state): State<AppState>) -> AppResult<Json<Value>> {
    let rows: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT estado FROM core_investmentproject \
         WHERE active = true AND estado IS NOT NULL AND estado <> '' ORDER BY estado",
    )
    .fetch_all(&state.pool)
    .await?;
    Ok(Json(json!({ "results": rows })))
}

async fn project_operator_list() -> Json<Value> {
    Json(json!({
        "results": [
            {"code": "", "label": "Todos los operadores"},
            {"code": "EPS", "label": "EPS (Empresa Prestadora de Servicios de Saneamiento)"},
            {"code": "JASS", "label": "JASS (Junta Administradora / Gestión Comunal)"},
            {"code": "ATM", "label": "ATM (Área Técnica Municipal)"},
            {"code": "MUNICIPAL", "label": "Municipalidad / Prestación Directa"},
            {"code": "NACIONAL", "label": "MVCS / Nacional (PNSU, PNSR)"},
        ]
    }))
}

fn sanitize_csv_value(val: Option<&Value>) -> String {
    let Some(v) = val else {
        return String::new();
    };
    let s = match v {
        Value::Null => return String::new(),
        Value::String(s) => s.clone(),
        other => other.to_string(),
    };
    if s.starts_with(['=', '+', '-', '@', '\t', '\r']) && s.parse::<f64>().is_err() {
        format!("'{s}")
    } else {
        s
    }
}

async fn project_export_csv(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Response> {
    let mut qb = QueryBuilder::<Postgres>::new(format!("SELECT {PROJECT_SELECT_COLS} FROM core_investmentproject p WHERE "));
    push_project_filters(&mut qb, &q, false);

    // Optional T2 node filter from project_export_csv
    let t2_node = non_empty(q.n2.as_deref())
        .or_else(|| non_empty(q.n1_5.as_deref()))
        .or_else(|| non_empty(q.n1.as_deref()))
        .or_else(|| non_empty(q.nodo.as_deref()));

    if let Some(node) = t2_node {
        qb.push(
            " AND p.codigo_inversion IN ( \
                SELECT DISTINCT p2.codigo_inversion \
                FROM t2_ccpp_asignacion a \
                JOIN core_centropoblado cp ON cp.codigo_inei = a.ccpp_id \
                JOIN core_projectcentropoblado pcp ON pcp.centro_poblado_id = cp.id \
                JOIN core_investmentproject p2 ON p2.id = pcp.project_id \
                WHERE a.n2_id = ",
        );
        qb.push_bind(node.to_string());
        qb.push(" OR a.n1_5_id = ");
        qb.push_bind(node.to_string());
        qb.push(" OR a.n1_id = ");
        qb.push_bind(node.to_string());
        qb.push(") ");
    } else if let Some(macro_id) = non_empty(q.macro_region.as_deref()) {
        qb.push(
            " AND p.codigo_inversion IN ( \
                SELECT DISTINCT p2.codigo_inversion \
                FROM t2_ccpp_asignacion a \
                JOIN catalog_t2geometry tg ON tg.node_id = a.n1_id \
                JOIN core_centropoblado cp ON cp.codigo_inei = a.ccpp_id \
                JOIN core_projectcentropoblado pcp ON pcp.centro_poblado_id = cp.id \
                JOIN core_investmentproject p2 ON p2.id = pcp.project_id \
                WHERE tg.level = 't2-n1' AND tg.active = true AND LOWER(tg.parent_node_id) = LOWER(",
        );
        qb.push_bind(macro_id.to_string());
        qb.push(")) ");
    }

    qb.push(" ORDER BY p.codigo_inversion LIMIT 50000");

    let rows = qb.build().fetch_all(&state.pool).await?;
    let fields = [
        "codigo_inversion", "codigo_snip", "nombre", "nivel", "entidad", "funcion",
        "estado", "departamento", "provincia", "distrito", "ubigeo", "latitud",
        "longitud", "presupuesto_planificado", "presupuesto_ejecutado", "costo_actualizado",
        "avance_ejecucion", "last_seen_at",
    ];

    let mut wtr = csv::Writer::from_writer(Vec::new());
    wtr.write_record(fields).map_err(|e| AppError::Internal(e.to_string()))?;
    for r in &rows {
        let obj = build_project_json(r);
        let rec: Vec<String> = fields
            .iter()
            .map(|f| sanitize_csv_value(obj.get(*f)))
            .collect();
        wtr.write_record(&rec).map_err(|e| AppError::Internal(e.to_string()))?;
    }
    let bytes = wtr.into_inner().map_err(|e| AppError::Internal(e.to_string()))?;
    let mut body = Vec::with_capacity(3 + bytes.len());
    body.extend_from_slice("\u{feff}".as_bytes());
    body.extend_from_slice(&bytes);

    let mut resp = body.into_response();
    resp.headers_mut().insert(
        CONTENT_TYPE,
        HeaderValue::from_static("text/csv; charset=utf-8"),
    );
    resp.headers_mut().insert(
        CONTENT_DISPOSITION,
        HeaderValue::from_static("attachment; filename=\"inversiones_mef.csv\""),
    );
    Ok(resp)
}

async fn project_detail(
    State(state): State<AppState>,
    Path(codigo_inversion): Path<String>,
) -> AppResult<Json<Value>> {
    let sql = format!(
        "SELECT {PROJECT_SELECT_COLS} FROM core_investmentproject p \
         WHERE p.codigo_inversion = $1 AND p.active = true LIMIT 1"
    );
    let row = sqlx::query(&sql)
        .bind(&codigo_inversion)
        .fetch_optional(&state.pool)
        .await?
        .ok_or_else(|| AppError::NotFound(format!("Project '{codigo_inversion}' not found")))?;

    let project_id: i64 = row.try_get("id")?;
    let ubigeo_p: String = row.try_get::<String, _>("ubigeo").unwrap_or_default().trim().to_string();

    let mut data = build_project_json(&row);
    let obj = data.as_object_mut().expect("obj");

    // Linked centros poblados
    let cp_rows = sqlx::query(
        "SELECT cp.codigo_inei, cp.nombre, cp.tipo, cp.ubigeo, cp.poblacion, cp.viviendas, \
         cp.altitud_msnm, cp.fuente, cp.anio_referencia, cp.geometry_method, cp.geometry_source, \
         (cp.geometry IS NOT NULL) AS has_geometry, (cp.coverage IS NOT NULL) AS has_coverage, \
         ST_Y(cp.geometry::geometry) AS lat, ST_X(cp.geometry::geometry) AS lon, \
         d.code AS dept_code, d.name AS dept_name, \
         pr.code AS prov_code, pr.name AS prov_name, \
         di.code AS dist_code, di.name AS dist_name, \
         c.id AS cuenca_id, c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         c.demand_cls AS cuenca_demand, c.supply_cls AS cuenca_supply \
         FROM core_projectcentropoblado pcp \
         JOIN core_centropoblado cp ON pcp.centro_poblado_id = cp.id \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_administrativeunit di ON cp.distrito_id = di.id \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id \
         WHERE pcp.project_id = $1",
    )
    .bind(project_id)
    .fetch_all(&state.pool)
    .await?;
    let cps: Vec<Value> = cp_rows.iter().map(build_cp_row_json).collect();
    obj.insert("centros_poblados".into(), Value::Array(cps));

    // Recent changes
    let change_rows = sqlx::query(
        "SELECT change_type, changed_at, previous_hash, new_hash \
         FROM core_investmentchange WHERE project_id = $1 ORDER BY changed_at DESC LIMIT 20",
    )
    .bind(project_id)
    .fetch_all(&state.pool)
    .await?;
    let changes: Vec<Value> = change_rows
        .iter()
        .map(|cr| {
            let dt: DateTime<Utc> = cr.try_get("changed_at").unwrap_or_default();
            json!({
                "change_type": cr.try_get::<String, _>("change_type").unwrap_or_default(),
                "changed_at": dt.to_rfc3339(),
                "previous_hash": cr.try_get::<Option<String>, _>("previous_hash").ok().flatten(),
                "new_hash": cr.try_get::<Option<String>, _>("new_hash").ok().flatten(),
            })
        })
        .collect();
    obj.insert("changes".into(), Value::Array(changes));

    // Territorial indicators by UBIGEO prefix
    if ubigeo_p.len() < 2 {
        obj.insert(
            "territorial_indicators_nota".into(),
            json!("Sin UBIGEO: no se puede asignar un indicador territorial"),
        );
    } else {
        let mut found_ti = None;
        let mut found_nivel = None;
        let checks: Vec<(&str, &str)> = [
            (ubigeo_p.len() >= 6, "DISTRICT", ubigeo_p.get(..6).unwrap_or("")),
            (ubigeo_p.len() >= 4, "PROVINCE", ubigeo_p.get(..4).unwrap_or("")),
            (ubigeo_p.len() >= 2, "DEPARTMENT", ubigeo_p.get(..2).unwrap_or("")),
        ]
        .into_iter()
        .filter(|(ok, _, _)| *ok)
        .map(|(_, lvl, code)| (lvl, code))
        .collect();

        for (lvl, code) in checks {
            let ti = sqlx::query(
                "SELECT ndwi, ndvi, precipitation_monthly_mm, wri_cls, wri_label, cuenca_nombre \
                 FROM core_territorialindicator WHERE level = $1 AND code = $2 LIMIT 1",
            )
            .bind(lvl)
            .bind(code)
            .fetch_optional(&state.pool)
            .await?;
            if let Some(r) = ti {
                found_ti = Some(r);
                found_nivel = Some(lvl);
                break;
            }
        }
        if let (Some(ti), Some(nivel_ti)) = (found_ti, found_nivel) {
            obj.insert(
                "territorial_indicators".into(),
                json!({
                    "ndwi": ti.try_get::<Option<f64>, _>("ndwi").ok().flatten(),
                    "ndvi": ti.try_get::<Option<f64>, _>("ndvi").ok().flatten(),
                    "precipitation": ti.try_get::<Option<f64>, _>("precipitation_monthly_mm").ok().flatten(),
                    "wri_cls": ti.try_get::<Option<i16>, _>("wri_cls").ok().flatten(),
                    "wri_label": ti.try_get::<String, _>("wri_label").unwrap_or_default(),
                    "cuenca_nombre": ti.try_get::<String, _>("cuenca_nombre").unwrap_or_default(),
                    "nivel_territorial": nivel_ti,
                }),
            );
            obj.insert("nivel_territorial".into(), json!(nivel_ti));
        } else {
            obj.insert(
                "territorial_indicators_nota".into(),
                json!(format!("No se encontró indicador territorial para UBIGEO {ubigeo_p}")),
            );
        }
    }

    Ok(Json(data))
}

async fn project_ssi_detail(
    State(state): State<AppState>,
    Path(codigo_inversion): Path<String>,
) -> AppResult<Json<Value>> {
    let exists: Option<i64> = sqlx::query_scalar(
        "SELECT id FROM core_investmentproject WHERE codigo_inversion = $1 LIMIT 1",
    )
    .bind(&codigo_inversion)
    .fetch_optional(&state.pool)
    .await?;

    if exists.is_none() {
        return Err(AppError::NotFound("Not found".into()));
    }

    let sql = format!(
        "SELECT {PROJECT_SELECT_COLS} FROM core_investmentproject p \
         WHERE p.codigo_inversion = $1 AND p.active = true LIMIT 1"
    );
    let op = if let Some(r) = sqlx::query(&sql).bind(&codigo_inversion).fetch_optional(&state.pool).await? {
        let p_json = build_project_json(&r);
        p_json.get("operador").cloned().unwrap_or_else(|| json!({}))
    } else {
        detect_operator("", "", "", "", "", "", "", &Map::new())
    };

    Ok(Json(json!({
        "codigo_inversion": codigo_inversion,
        "source": "MEF SSI database",
        "ssi_url": format!("https://ofi5.mef.gob.pe/ssi/Ssi/Index?codigo={codigo_inversion}"),
        "detalles_ssi": {},
        "operador": op,
    })))
}

// ============================================================================
// /api/cuencas/
// ============================================================================

async fn cuenca_list(
    State(state): State<AppState>,
    Query(q): Query<PageParams>,
) -> AppResult<Json<Value>> {
    let (limit, offset) = parse_page(q.limit.as_deref(), q.offset.as_deref(), 50);
    let total: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM core_cuenca")
        .fetch_one(&state.pool)
        .await?;
    let rows = sqlx::query(
        "SELECT id, codigo_hydrosheds, nombre, nivel, demanda_futura, oferta_futura, bivar_cls \
         FROM core_cuenca ORDER BY id LIMIT $1 OFFSET $2",
    )
    .bind(limit)
    .bind(offset)
    .fetch_all(&state.pool)
    .await?;

    let results: Vec<Value> = rows
        .iter()
        .map(|r| {
            json!({
                "id": r.try_get::<i64, _>("id").unwrap_or_default(),
                "codigo_hydrosheds": r.try_get::<String, _>("codigo_hydrosheds").unwrap_or_default(),
                "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
                "nivel": r.try_get::<Option<i16>, _>("nivel").ok().flatten(),
                "demanda_futura": r.try_get::<Option<f64>, _>("demanda_futura").ok().flatten(),
                "oferta_futura": r.try_get::<Option<f64>, _>("oferta_futura").ok().flatten(),
                "bivar_cls": r.try_get::<Option<i16>, _>("bivar_cls").ok().flatten(),
            })
        })
        .collect();

    Ok(Json(json!({
        "count": total,
        "offset": offset,
        "limit": limit,
        "results": results,
    })))
}

// ============================================================================
// /api/analytics/priorizacion/
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct PriorizacionParams {
    limit: Option<String>,
    offset: Option<String>,
    departamento: Option<String>,
    provincia: Option<String>,
    cuenca: Option<String>,
    solo_brecha: Option<String>,
}

async fn priorizacion_list(
    State(state): State<AppState>,
    Query(q): Query<PriorizacionParams>,
) -> AppResult<Json<Value>> {
    let limit = match q.limit.as_deref() {
        Some(raw) => raw
            .parse::<i64>()
            .map_err(|_| AppError::BadRequest("Invalid limit or offset parameter.".into()))?
            .clamp(1, 100),
        None => 25,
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

    let mut base_where = String::from(" WHERE 1=1 ");
    let mut binds: Vec<String> = Vec::new();
    if let Some(dept) = non_empty(q.departamento.as_deref()) {
        binds.push(dept.to_string());
        base_where.push_str(&format!(" AND LOWER(d.name) = LOWER(${}) ", binds.len()));
    }
    if let Some(prov) = non_empty(q.provincia.as_deref()) {
        binds.push(prov.to_string());
        base_where.push_str(&format!(" AND LOWER(pr.name) = LOWER(${}) ", binds.len()));
    }
    if let Some(cuenca) = non_empty(q.cuenca.as_deref()) {
        if cuenca.chars().all(|c| c.is_ascii_digit()) {
            binds.push(cuenca.to_string());
            let idx = binds.len();
            base_where.push_str(&format!(" AND (c.codigo_hydrosheds = ${idx} OR c.id::text = ${idx}) "));
        } else {
            binds.push(cuenca.to_string());
            base_where.push_str(&format!(" AND c.codigo_hydrosheds = ${} ", binds.len()));
        }
    }
    if solo_brecha {
        base_where.push_str(
            " AND NOT EXISTS (SELECT 1 FROM core_projectcentropoblado pcp \
              JOIN core_investmentproject p ON pcp.project_id = p.id \
              WHERE pcp.centro_poblado_id = cp.id AND p.active = true) ",
        );
    }

    let count_sql = format!(
        "SELECT COUNT(*) FROM core_centropoblado cp \
         LEFT JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         LEFT JOIN core_administrativeunit pr ON cp.provincia_id = pr.id \
         LEFT JOIN core_cuenca c ON cp.cuenca_id = c.id {base_where}"
    );
    let mut count_q = sqlx::query_scalar::<_, i64>(&count_sql);
    for b in &binds {
        count_q = count_q.bind(b);
    }
    let total: i64 = count_q.fetch_one(&state.pool).await?;

    let candidate_limit = total.min((offset + limit * 10).max(300));
    let data_sql = format!(
        "SELECT cp.id, cp.codigo_inei, cp.nombre, cp.poblacion, cp.viviendas, \
         d.name AS dept_name, pr.name AS prov_name, di.name AS dist_name, \
         c.nombre AS cuenca_nombre, c.bivar_cls AS cuenca_bivar, \
         (c2017.id IS NOT NULL) AS has_censo, \
         c2017.agua_red_publica_pct, c2017.desague_red_publica_pct, c2017.agua_servicio_diario_pct, \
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
         {base_where} \
         ORDER BY c2017.agua_red_publica_pct ASC NULLS LAST, cp.poblacion DESC NULLS LAST \
         LIMIT {candidate_limit}"
    );
    let mut data_q = sqlx::query(&data_sql);
    for b in &binds {
        data_q = data_q.bind(b);
    }
    let items = data_q.fetch_all(&state.pool).await?;

    let codes: Vec<String> = items
        .iter()
        .filter_map(|r| r.try_get::<String, _>("codigo_inei").ok())
        .collect();
    let mut t2_map: HashMap<String, (Option<String>, Option<String>, Option<String>)> = HashMap::new();
    if !codes.is_empty() {
        let t2_rows = sqlx::query(
            "SELECT DISTINCT ON (a.ccpp_id) a.ccpp_id, a.n1_id, a.n1_5_id, a.n2_id \
             FROM t2_ccpp_asignacion a \
             JOIN t2_version v ON a.version_id = v.id \
             WHERE a.ccpp_id = ANY($1) \
             ORDER BY a.ccpp_id, v.creado_en DESC",
        )
        .bind(&codes)
        .fetch_all(&state.pool)
        .await
        .unwrap_or_else(|e| {
            tracing::warn!(error = %e, "priorizacion_list: t2_ccpp_asignacion lookup failed");
            Vec::new()
        });
        for tr in t2_rows {
            if let Ok(cid) = tr.try_get::<String, _>("ccpp_id") {
                t2_map.insert(
                    cid,
                    (
                        tr.try_get("n1_id").ok().flatten(),
                        tr.try_get("n1_5_id").ok().flatten(),
                        tr.try_get("n2_id").ok().flatten(),
                    ),
                );
            }
        }
    }

    let mut calculated: Vec<(f64, i32, Value)> = Vec::with_capacity(items.len());
    for r in &items {
        let codigo_inei: String = r.try_get("codigo_inei").unwrap_or_default();
        let agua: Option<f64> = r.try_get("agua_red_publica_pct").ok().flatten();
        let desague: Option<f64> = r.try_get("desague_red_publica_pct").ok().flatten();
        let cont: Option<f64> = r.try_get("agua_servicio_diario_pct").ok().flatten();
        let nbi_1: Option<f64> = r.try_get("nbi_poblacion_al_menos_una_pct").ok().flatten();
        let sin_disp: Option<f64> = r.try_get("sin_disposicion_sanitaria_pct").ok().flatten();
        let has_censo: bool = r.try_get("has_censo").unwrap_or(false);
        let pob: i32 = r.try_get::<Option<i32>, _>("poblacion").ok().flatten().unwrap_or(0);

        let p_data = compute_priority(&PriorityInput {
            agua_red_publica_pct: agua,
            desague_red_publica_pct: desague,
            nbi_poblacion_al_menos_una_pct: nbi_1,
            sin_disposicion_sanitaria_pct: sin_disp,
            educacion_baja_25mas_pct: r.try_get("educacion_baja_25mas_pct").ok().flatten(),
            has_censo,
            cuenca_nombre: r.try_get("cuenca_nombre").ok().flatten(),
            cuenca_bivar_cls: r.try_get("cuenca_bivar").ok().flatten(),
            active_projects: r.try_get("active_projects").unwrap_or(0),
        });

        let score = p_data["score"].as_f64().unwrap_or(50.0);
        let nbi_val = if has_censo { nbi_1.or(sin_disp) } else { None };
        let (n1_id, n1_5_id, n2_id) = t2_map.get(&codigo_inei).cloned().unwrap_or((None, None, None));

        let row_json = json!({
            "codigo_inei": codigo_inei,
            "nombre": r.try_get::<String, _>("nombre").unwrap_or_default(),
            "departamento": r.try_get::<Option<String>, _>("dept_name").ok().flatten().unwrap_or_default(),
            "provincia": r.try_get::<Option<String>, _>("prov_name").ok().flatten().unwrap_or_default(),
            "distrito": r.try_get::<Option<String>, _>("dist_name").ok().flatten().unwrap_or_default(),
            "poblacion": pob,
            "viviendas": r.try_get::<Option<i32>, _>("viviendas").ok().flatten().unwrap_or(0),
            "cuenca_nombre": r.try_get::<Option<String>, _>("cuenca_nombre").ok().flatten().unwrap_or_else(|| "No asignada".into()),
            "aqueduct_bivar": r.try_get::<Option<i16>, _>("cuenca_bivar").ok().flatten(),
            "score": score,
            "urgency": p_data["urgency"],
            "urgency_label": p_data["urgency_label"],
            "recommendation": p_data["recommendation"],
            "water_deficit_pct": agua.map(|v| round1(100.0 - v)),
            "sanitation_deficit_pct": desague.map(|v| round1(100.0 - v)),
            "continuity_deficit_pct": cont.map(|v| round1(100.0 - v)),
            "nbi_pct": nbi_val.map(round1),
            "n1_id": n1_id,
            "n1_5_id": n1_5_id,
            "n2_id": n2_id,
            "active_projects": p_data["active_projects"],
            "components": p_data["components"],
        });
        calculated.push((score, pob, row_json));
    }

    calculated.sort_by(|a, b| {
        b.0.partial_cmp(&a.0)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| b.1.cmp(&a.1))
    });

    let start = (offset as usize).min(calculated.len());
    let end = (start + limit as usize).min(calculated.len());
    let rows: Vec<Value> = calculated[start..end].iter().map(|x| x.2.clone()).collect();

    Ok(Json(json!({
        "count": total,
        "offset": offset,
        "limit": limit,
        "results": rows,
    })))
}

// ============================================================================
// /api/analytics/territorio/ & /api/analytics/departamento-resumen/
// ============================================================================

#[derive(Debug, Deserialize, Default)]
struct TerritorioParams {
    nivel: Option<String>,
    codigo: Option<String>,
    #[serde(flatten)]
    project_filters: ProjectFilterParams,
}

async fn resolve_admin_unit(
    pool: &sqlx::PgPool,
    nivel: &str,
    codigo: &str,
) -> AppResult<Option<(i64, String, String, String)>> {
    if codigo.is_empty() {
        return Ok(None);
    }
    let codigo_sp = codigo.replace('_', " ").trim().to_string();
    let direct = sqlx::query(
        "SELECT id, code, name, level FROM core_administrativeunit \
         WHERE level = $1 AND (LOWER(code) = LOWER($2) OR LOWER(name) = LOWER($2) OR LOWER(name) = LOWER($3)) \
         LIMIT 1",
    )
    .bind(nivel)
    .bind(codigo)
    .bind(&codigo_sp)
    .fetch_optional(pool)
    .await?;

    if let Some(r) = direct {
        return Ok(Some((
            r.try_get("id")?,
            r.try_get("code")?,
            r.try_get("name")?,
            r.try_get("level")?,
        )));
    }

    let norm_target = norm_unit_name(codigo);
    let cands = sqlx::query("SELECT id, code, name, level FROM core_administrativeunit WHERE level = $1")
        .bind(nivel)
        .fetch_all(pool)
        .await?;
    for c in cands {
        let code: String = c.try_get("code")?;
        let name: String = c.try_get("name")?;
        if norm_unit_name(&name) == norm_target || norm_unit_name(&code) == norm_target {
            return Ok(Some((c.try_get("id")?, code, name, c.try_get("level")?)));
        }
    }

    if nivel == "DEPARTMENT" {
        let alias = match norm_target.as_str() {
            "CALLAO" => Some(("07", "CALLAO")),
            "LIMA METROPOLITANA" | "LIMA PROVINCIAS" | "LIMA REGION" | "LIMA REGION NORTE" | "LIMA REGION SUR" => {
                Some(("15", "LIMA"))
            }
            _ => None,
        };
        if let Some((code_a, name_a)) = alias {
            let r = sqlx::query(
                "SELECT id, code, name, level FROM core_administrativeunit \
                 WHERE level = 'DEPARTMENT' AND (code = $1 OR LOWER(name) = LOWER($2)) LIMIT 1",
            )
            .bind(code_a)
            .bind(name_a)
            .fetch_optional(pool)
            .await?;
            if let Some(r) = r {
                return Ok(Some((
                    r.try_get("id")?,
                    r.try_get("code")?,
                    r.try_get("name")?,
                    r.try_get("level")?,
                )));
            }
        }
    }

    Ok(None)
}

async fn compute_territorial_rollup(
    pool: &sqlx::PgPool,
    nivel: &str,
    codigo: &str,
    proj_params: &ProjectFilterParams,
) -> AppResult<Option<Value>> {
    let Some((unit_id, unit_code, unit_name, unit_level)) =
        resolve_admin_unit(pool, nivel, codigo).await?
    else {
        return Ok(None);
    };

    let fk_col = match nivel {
        "DEPARTMENT" => "departamento_id",
        "PROVINCE" => "provincia_id",
        "DISTRICT" => "distrito_id",
        _ => return Ok(None),
    };

    let n_total_ccpp: i64 = sqlx::query_scalar(&format!(
        "SELECT COUNT(*) FROM core_centropoblado WHERE {fk_col} = $1"
    ))
    .bind(unit_id)
    .fetch_one(pool)
    .await?;

    let censo_rows = sqlx::query(&format!(
        "SELECT c2017.viviendas_agua_respuesta, c2017.agua_red_publica_pct, \
         c2017.viviendas_saneamiento_respuesta, c2017.desague_red_publica_pct, \
         c2017.viviendas_continuidad_respuesta, c2017.agua_servicio_diario_pct, \
         c2017.poblacion_censada, c2017.nbi_poblacion_al_menos_una_pct, c2017.sin_disposicion_sanitaria_pct \
         FROM core_centropobladocenso2017 c2017 \
         JOIN core_centropoblado cp ON c2017.centro_poblado_id = cp.id \
         WHERE cp.{fk_col} = $1"
    ))
    .bind(unit_id)
    .fetch_all(pool)
    .await?;

    let mut agua_rows = Vec::with_capacity(censo_rows.len());
    let mut desague_rows = Vec::with_capacity(censo_rows.len());
    let mut cont_rows = Vec::with_capacity(censo_rows.len());
    let mut nbi_den_total: i64 = 0;
    let mut nbi_num_total: f64 = 0.0;

    for r in &censo_rows {
        agua_rows.push((
            r.try_get::<Option<i32>, _>("viviendas_agua_respuesta").ok().flatten(),
            r.try_get::<Option<f64>, _>("agua_red_publica_pct").ok().flatten(),
        ));
        desague_rows.push((
            r.try_get::<Option<i32>, _>("viviendas_saneamiento_respuesta").ok().flatten(),
            r.try_get::<Option<f64>, _>("desague_red_publica_pct").ok().flatten(),
        ));
        cont_rows.push((
            r.try_get::<Option<i32>, _>("viviendas_continuidad_respuesta").ok().flatten(),
            r.try_get::<Option<f64>, _>("agua_servicio_diario_pct").ok().flatten(),
        ));
        let pob_den: Option<i32> = r.try_get("poblacion_censada").ok().flatten();
        let nbi_1: Option<f64> = r.try_get("nbi_poblacion_al_menos_una_pct").ok().flatten();
        let sin_disp: Option<f64> = r.try_get("sin_disposicion_sanitaria_pct").ok().flatten();
        if let (Some(pd), Some(nv)) = (pob_den, nbi_1.or(sin_disp)) {
            if pd > 0 {
                nbi_den_total += pd as i64;
                nbi_num_total += (pd as f64) * nv / 100.0;
            }
        }
    }

    let agua_sin_red = calculate_service_metric(&agua_rows, n_total_ccpp, &unit_level, &unit_code, &unit_name);
    let desague_sin_red = calculate_service_metric(&desague_rows, n_total_ccpp, &unit_level, &unit_code, &unit_name);
    let sin_servicio_diario = calculate_service_metric(&cont_rows, n_total_ccpp, &unit_level, &unit_code, &unit_name);

    let nbi_pct_val = if nbi_den_total > 0 {
        Some(round2(100.0 * nbi_num_total / nbi_den_total as f64))
    } else {
        None
    };
    let nbi_count_val = if nbi_den_total > 0 {
        Some(nbi_num_total.round() as i64)
    } else {
        None
    };

    // 2. Cartera
    let mut qb = QueryBuilder::<Postgres>::new(
        "SELECT DISTINCT ON (p.codigo_inversion) \
         p.codigo_inversion, p.costo_actualizado::float8 AS costo_actualizado, \
         p.presupuesto_ejecutado::float8 AS presupuesto_ejecutado, \
         p.avance_ejecucion, p.estado, p.raw_payload \
         FROM core_investmentproject p WHERE ",
    );
    push_project_filters(&mut qb, proj_params, true);
    qb.push(" AND p.ubigeo IS NOT NULL AND p.ubigeo <> '' ");
    match nivel {
        "DISTRICT" => {
            qb.push(" AND p.ubigeo = ");
            qb.push_bind(unit_code.clone());
        }
        "PROVINCE" => {
            qb.push(" AND p.ubigeo LIKE ");
            qb.push_bind(format!("{unit_code}%"));
            qb.push(" AND LENGTH(p.ubigeo) >= 4 ");
        }
        "DEPARTMENT" => {
            qb.push(" AND p.ubigeo LIKE ");
            qb.push_bind(format!("{unit_code}%"));
            qb.push(" AND LENGTH(p.ubigeo) >= 2 ");
        }
        _ => {}
    }
    qb.push(" ORDER BY p.codigo_inversion");
    let proj_rows = qb.build().fetch_all(pool).await?;

    let n_cui = proj_rows.len() as i64;
    let mut costos = Vec::new();
    let mut dev_validos = Vec::new();
    let mut sum_dev = 0.0_f64;
    let mut sum_cost = 0.0_f64;
    let mut n_both: i64 = 0;
    let mut n_src_pe: i64 = 0;
    let mut n_src_payload: i64 = 0;
    let mut n_cui_sin_dev_12m: i64 = 0;
    let mut por_estado: HashMap<String, i64> = HashMap::new();
    let mut n_avance_dudoso: i64 = 0;

    for pr in &proj_rows {
        let costo: Option<f64> = pr.try_get("costo_actualizado").ok().flatten();
        let pe: Option<f64> = pr.try_get("presupuesto_ejecutado").ok().flatten();
        let av: Option<f64> = pr.try_get("avance_ejecucion").ok().flatten();
        let est: String = pr.try_get::<String, _>("estado").unwrap_or_default().trim().to_string();
        let raw_val: Value = pr.try_get("raw_payload").unwrap_or_else(|_| json!({}));
        let raw = raw_val.as_object().cloned().unwrap_or_default();

        if let Some(c) = costo {
            costos.push(c);
        }
        let info = extract_devengado_info(costo, pe, &raw);
        if let Some(d) = info.devengado_acumulado {
            dev_validos.push(d);
            if let Some(c) = costo {
                if c > 0.0 && d >= 0.0 {
                    sum_dev += d;
                    sum_cost += c;
                    n_both += 1;
                    match info.devengado_acumulado_fuente.as_deref() {
                        Some("presupuesto_ejecutado") => n_src_pe += 1,
                        Some("payload: DEVEN_ACUMUL_ANIO_ANT + DEV_ANIO_ACTUAL") => n_src_payload += 1,
                        _ => {}
                    }
                }
            }
        }
        if info.meses_desde_ultimo_devengado.is_some_and(|m| m >= 12) {
            n_cui_sin_dev_12m += 1;
        }
        let est_key = if est.is_empty() { "DESCONOCIDO".to_string() } else { est };
        *por_estado.entry(est_key).or_insert(0) += 1;
        if av.is_some_and(|a| !(0.0..=100.0).contains(&a)) {
            n_avance_dudoso += 1;
        }
    }

    let n_cui_sin_costo = n_cui - costos.len() as i64;
    let costo_unico = if costos.is_empty() {
        None
    } else {
        Some(round2(costos.iter().sum::<f64>()))
    };
    let devengado_unico = if dev_validos.is_empty() {
        None
    } else {
        Some(round2(dev_validos.iter().sum::<f64>()))
    };

    let mut av_extra = Map::new();
    av_extra.insert(
        "n_por_fuente".into(),
        json!({
            "presupuesto_ejecutado": n_src_pe,
            "payload: DEVEN_ACUMUL_ANIO_ANT + DEV_ANIO_ACTUAL": n_src_payload,
        }),
    );
    let avance_ponderado = build_metric(MetricParams {
        numerator: if n_both > 0 { Some(sum_dev) } else { None },
        denominator: if n_both > 0 { Some(sum_cost) } else { None },
        n_total: Some(n_cui),
        n_with_value: Some(n_both),
        source: Some("MEF · Consulta Amigable / GeoInvierte".into()),
        formula_version: Some("rollup-v1".into()),
        unit_type: Some(unit_level.clone()),
        unit_code: Some(unit_code.clone()),
        unit_name: Some(unit_name.clone()),
        extra: av_extra,
        ..Default::default()
    });

    let mut cartera = Map::new();
    cartera.insert("n_cui".into(), json!(n_cui));
    cartera.insert("costo_unico".into(), json!(costo_unico));
    cartera.insert("n_cui_sin_costo".into(), json!(n_cui_sin_costo));
    cartera.insert("devengado_unico".into(), json!(devengado_unico));
    cartera.insert("avance_financiero_ponderado".into(), avance_ponderado);
    cartera.insert("por_estado".into(), json!(por_estado));
    cartera.insert("n_avance_dudoso".into(), json!(n_avance_dudoso));
    cartera.insert("n_cui_sin_devengado_12m".into(), json!(n_cui_sin_dev_12m));

    if nivel == "DEPARTMENT" {
        let mut su_qb = QueryBuilder::<Postgres>::new(
            "SELECT COUNT(DISTINCT p.codigo_inversion) FROM core_investmentproject p WHERE ",
        );
        push_project_filters(&mut su_qb, proj_params, true);
        su_qb.push(" AND (p.ubigeo IS NULL OR p.ubigeo = '') AND LOWER(p.departamento) = LOWER(");
        su_qb.push_bind(unit_name.clone());
        su_qb.push(") ");
        let n_sin_ubigeo: i64 = su_qb.build_query_scalar().fetch_one(pool).await?;
        cartera.insert("n_cui_sin_ubigeo".into(), json!(n_sin_ubigeo));
    }

    let agua_sin_red_pct = agua_sin_red.get("value").and_then(|v| v.as_f64());
    let agua_red_pct = agua_sin_red_pct.map(|v| round2(100.0 - v));
    let agua_sin_red_viv = agua_sin_red
        .get("numerator")
        .and_then(|v| v.as_f64())
        .map(|v| v.round() as i64);

    let sin_cont_pct = sin_servicio_diario.get("value").and_then(|v| v.as_f64());
    let cont_pct = sin_cont_pct.map(|v| round2(100.0 - v));
    let sin_cont_viv = sin_servicio_diario
        .get("numerator")
        .and_then(|v| v.as_f64())
        .map(|v| v.round() as i64);

    let desague_sin_red_pct = desague_sin_red.get("value").and_then(|v| v.as_f64());
    let desague_red_pct = desague_sin_red_pct.map(|v| round2(100.0 - v));
    let desague_sin_red_viv = desague_sin_red
        .get("numerator")
        .and_then(|v| v.as_f64())
        .map(|v| v.round() as i64);

    Ok(Some(json!({
        "unidad": {
            "nivel": unit_level,
            "codigo": unit_code,
            "nombre": unit_name,
        },
        "servicio": {
            "agua_sin_red": agua_sin_red,
            "desague_sin_red": desague_sin_red,
            "sin_servicio_diario": sin_servicio_diario,
        },
        "cartera": Value::Object(cartera),
        "formula_version": "rollup-v1",
        "agua_sin_red_pct": agua_sin_red_pct,
        "agua_red_pct": agua_red_pct,
        "agua_sin_red": agua_sin_red_viv,
        "sin_continuidad_pct": sin_cont_pct,
        "continuidad_pct": cont_pct,
        "sin_continuidad_24h": sin_cont_viv,
        "desague_sin_red_pct": desague_sin_red_pct,
        "desague_red_pct": desague_red_pct,
        "desague_sin_red": desague_sin_red_viv,
        "nbi_pct": nbi_pct_val,
        "nbi_1_o_mas_pct": nbi_pct_val,
        "nbi_1_o_mas": nbi_count_val,
    })))
}

async fn territorio_analytics(
    State(state): State<AppState>,
    Query(q): Query<TerritorioParams>,
) -> AppResult<Json<Value>> {
    let nivel = q.nivel.as_deref().unwrap_or("").trim().to_uppercase();
    let codigo = q.codigo.as_deref().unwrap_or("").trim().to_string();
    if nivel.is_empty() || codigo.is_empty() {
        return Err(AppError::BadRequest(
            "Parámetros 'nivel' y 'codigo' son obligatorios.".into(),
        ));
    }
    if !matches!(nivel.as_str(), "DEPARTMENT" | "PROVINCE" | "DISTRICT") {
        return Err(AppError::BadRequest(format!(
            "Nivel inválido '{nivel}'. Debe ser DEPARTMENT, PROVINCE o DISTRICT."
        )));
    }

    let data = compute_territorial_rollup(&state.pool, &nivel, &codigo, &q.project_filters)
        .await?
        .ok_or_else(|| {
            AppError::NotFound(format!(
                "No se encontró la unidad territorial de nivel {nivel} y código {codigo}."
            ))
        })?;

    Ok(Json(data))
}

#[derive(Debug, Deserialize, Default)]
struct TerritorioLoteParams {
    nivel: Option<String>,
    padre: Option<String>,
    #[serde(flatten)]
    project_filters: ProjectFilterParams,
}

async fn territorio_lote_analytics(
    State(state): State<AppState>,
    Query(q): Query<TerritorioLoteParams>,
) -> AppResult<Json<Value>> {
    let nivel = q.nivel.as_deref().unwrap_or("").trim().to_uppercase();
    let padre = q.padre.as_deref().unwrap_or("").trim().to_string();
    if nivel.is_empty() || padre.is_empty() {
        return Err(AppError::BadRequest(
            "Parámetros 'nivel' y 'padre' son obligatorios.".into(),
        ));
    }
    if !matches!(nivel.as_str(), "PROVINCE" | "DISTRICT") {
        return Err(AppError::BadRequest(format!(
            "Nivel inválido '{nivel}'. Debe ser PROVINCE o DISTRICT."
        )));
    }

    let parent_level = if nivel == "PROVINCE" || padre.len() == 2 {
        "DEPARTMENT"
    } else {
        "PROVINCE"
    };
    let parent_id: Option<i64> = sqlx::query_scalar(
        "SELECT id FROM core_administrativeunit WHERE level = $1 AND code = $2 LIMIT 1",
    )
    .bind(parent_level)
    .bind(&padre)
    .fetch_optional(&state.pool)
    .await?;

    let Some(pid) = parent_id else {
        return Err(AppError::NotFound(format!(
            "No se encontró la unidad territorial padre '{padre}' para nivel {nivel}."
        )));
    };

    let child_rows = if nivel == "DISTRICT" && padre.len() == 2 {
        sqlx::query(
            "SELECT id, code, name, level FROM core_administrativeunit \
             WHERE level = 'DISTRICT' AND code LIKE $1 ORDER BY code",
        )
        .bind(format!("{padre}%"))
        .fetch_all(&state.pool)
        .await?
    } else {
        sqlx::query(
            "SELECT id, code, name, level FROM core_administrativeunit \
             WHERE level = $1 AND parent_id = $2 ORDER BY code",
        )
        .bind(&nivel)
        .bind(pid)
        .fetch_all(&state.pool)
        .await?
    };

    if child_rows.is_empty() {
        return Ok(Json(json!({
            "nivel": nivel,
            "padre": padre,
            "total": 0,
            "unidades": [],
            "results": [],
            "formula_version": "rollup-v1",
        })));
    }

    let child_ids: Vec<i64> = child_rows.iter().map(|r| r.try_get("id").unwrap_or(0)).collect();
    let fk_col = if nivel == "PROVINCE" { "provincia_id" } else { "distrito_id" };

    // CCPP stats
    let ccpp_rows = sqlx::query(&format!(
        "SELECT {fk_col} AS uid, COUNT(*) AS total_ccpp, SUM(poblacion)::bigint AS total_pob, \
         COUNT(*) FILTER (WHERE poblacion IS NOT NULL) AS ccpp_con_pob \
         FROM core_centropoblado WHERE {fk_col} = ANY($1) GROUP BY {fk_col}"
    ))
    .bind(&child_ids)
    .fetch_all(&state.pool)
    .await?;

    let mut ccpp_map: HashMap<i64, (i64, Option<i64>, i64)> = HashMap::new();
    for r in ccpp_rows {
        let uid: i64 = r.try_get("uid")?;
        ccpp_map.insert(
            uid,
            (
                r.try_get("total_ccpp").unwrap_or(0),
                r.try_get("total_pob").ok().flatten(),
                r.try_get("ccpp_con_pob").unwrap_or(0),
            ),
        );
    }

    // Censo rows
    let censo_rows = sqlx::query(&format!(
        "SELECT cp.{fk_col} AS uid, c2017.viviendas_agua_respuesta, c2017.agua_red_publica_pct \
         FROM core_centropobladocenso2017 c2017 \
         JOIN core_centropoblado cp ON c2017.centro_poblado_id = cp.id \
         WHERE cp.{fk_col} = ANY($1)"
    ))
    .bind(&child_ids)
    .fetch_all(&state.pool)
    .await?;

    let mut censo_by_uid: HashMap<i64, Vec<(Option<i32>, Option<f64>)>> = HashMap::new();
    for r in censo_rows {
        let uid: i64 = r.try_get("uid")?;
        censo_by_uid.entry(uid).or_default().push((
            r.try_get("viviendas_agua_respuesta").ok().flatten(),
            r.try_get("agua_red_publica_pct").ok().flatten(),
        ));
    }

    // Projects
    let mut pqb = QueryBuilder::<Postgres>::new(
        "SELECT p.codigo_inversion, p.ubigeo, p.costo_actualizado::float8 AS costo_actualizado \
         FROM core_investmentproject p WHERE ",
    );
    push_project_filters(&mut pqb, &q.project_filters, true);
    pqb.push(" AND p.ubigeo IS NOT NULL AND p.ubigeo <> '' AND p.ubigeo LIKE ");
    pqb.push_bind(format!("{padre}%"));

    let proj_rows = pqb.build().fetch_all(&state.pool).await?;
    let child_codes: HashSet<String> = child_rows
        .iter()
        .filter_map(|r| r.try_get::<String, _>("code").ok())
        .collect();

    let mut cui_seen_by_code: HashMap<String, HashSet<String>> = HashMap::new();
    let mut costos_by_code: HashMap<String, Vec<Option<f64>>> = HashMap::new();
    for r in proj_rows {
        let ubg: String = r.try_get("ubigeo").unwrap_or_default();
        let cui: String = r.try_get("codigo_inversion").unwrap_or_default();
        let costo: Option<f64> = r.try_get("costo_actualizado").ok().flatten();
        let u_code = if nivel == "DISTRICT" {
            ubg.as_str()
        } else if ubg.len() >= 4 {
            &ubg[..4]
        } else {
            continue;
        };
        if child_codes.contains(u_code) {
            let seen = cui_seen_by_code.entry(u_code.to_string()).or_default();
            if seen.insert(cui) {
                costos_by_code.entry(u_code.to_string()).or_default().push(costo);
            }
        }
    }

    let mut items = Vec::with_capacity(child_rows.len());
    for u in child_rows {
        let uid: i64 = u.try_get("id")?;
        let ucode: String = u.try_get("code")?;
        let uname: String = u.try_get("name")?;
        let ulevel: String = u.try_get("level")?;

        let (n_ccpp, total_pob, n_ccpp_con_pob) = ccpp_map.get(&uid).copied().unwrap_or((0, None, 0));
        let poblacion = if n_ccpp_con_pob > 0 { total_pob } else { None };

        let n_cui = cui_seen_by_code.get(&ucode).map_or(0, |s| s.len() as i64);
        let costos: Vec<f64> = costos_by_code
            .get(&ucode)
            .map(|v| v.iter().flatten().copied().collect())
            .unwrap_or_default();
        let n_cui_sin_costo = n_cui - costos.len() as i64;
        let costo_unico = if costos.is_empty() {
            None
        } else {
            Some(round2(costos.iter().sum::<f64>()))
        };

        let soles_por_habitante = match (costo_unico, poblacion) {
            (Some(c), Some(p)) if p > 0 => Some(round2(c / p as f64)),
            _ => None,
        };

        let empty_vec = Vec::new();
        let deficit_agua_sin_red = calculate_service_metric(
            censo_by_uid.get(&uid).unwrap_or(&empty_vec),
            n_ccpp,
            &ulevel,
            &ucode,
            &uname,
        );

        let missing_pob = if poblacion.is_none() { Some(MissingReason::SinDato.as_str()) } else { None };
        let missing_costo = if costo_unico.is_none() { Some(MissingReason::SinDato.as_str()) } else { None };
        let missing_sph = if soles_por_habitante.is_none() {
            if poblacion == Some(0) && costo_unico.is_some() {
                Some(MissingReason::NoCalculable.as_str())
            } else {
                Some(MissingReason::SinDato.as_str())
            }
        } else {
            None
        };

        items.push(json!({
            "codigo": ucode,
            "nombre": uname,
            "n_ccpp": n_ccpp,
            "poblacion": poblacion,
            "n_ccpp_con_poblacion": n_ccpp_con_pob,
            "n_cui": n_cui,
            "costo_unico": costo_unico,
            "n_cui_sin_costo": n_cui_sin_costo,
            "soles_por_habitante": soles_por_habitante,
            "deficit_agua_sin_red": deficit_agua_sin_red,
            "missing_reason": {
                "poblacion": missing_pob,
                "costo_unico": missing_costo,
                "soles_por_habitante": missing_sph,
                "deficit_agua_sin_red": deficit_agua_sin_red.get("missing_reason").cloned().unwrap_or(Value::Null),
            },
        }));
    }

    Ok(Json(json!({
        "nivel": nivel,
        "padre": padre,
        "total": items.len(),
        "unidades": items,
        "results": items,
        "formula_version": "rollup-v1",
    })))
}

async fn department_summary_analytics(
    State(state): State<AppState>,
    Query(q): Query<ProjectFilterParams>,
) -> AppResult<Json<Value>> {
    let dept = non_empty(q.departamento.as_deref())
        .unwrap_or("AMAZONAS")
        .to_string();

    let mut params = q.clone();
    params.departamento = Some(dept.clone());

    let mut pqb = QueryBuilder::<Postgres>::new(
        "SELECT p.entidad, p.nombre, p.descripcion, p.departamento, p.provincia, p.distrito, \
         p.nivel, p.estado, p.costo_actualizado::float8 AS costo_actualizado, \
         p.avance_ejecucion, p.raw_payload \
         FROM core_investmentproject p WHERE ",
    );
    push_project_filters(&mut pqb, &params, false);
    let proj_rows = pqb.build().fetch_all(&state.pool).await?;

    let total_proj = proj_rows.len() as i64;
    let mut costo_sum = 0.0_f64;
    let mut has_costo = false;
    let mut av_sum = 0.0_f64;
    let mut av_cnt = 0_i64;
    let mut cierre_count = 0_i64;
    let mut gn_count = 0_i64;
    let mut gr_count = 0_i64;
    let mut gl_count = 0_i64;
    let mut eps_count = 0_i64;
    let mut jass_count = 0_i64;
    let mut atm_count = 0_i64;
    let mut muni_count = 0_i64;

    for r in &proj_rows {
        if let Some(c) = r.try_get::<Option<f64>, _>("costo_actualizado").ok().flatten() {
            costo_sum += c;
            has_costo = true;
        }
        if let Some(a) = r.try_get::<Option<f64>, _>("avance_ejecucion").ok().flatten() {
            av_sum += a;
            av_cnt += 1;
        }
        let est = r.try_get::<String, _>("estado").unwrap_or_default().to_uppercase();
        if est.contains("CERRAD") || est.contains("LIQUID") {
            cierre_count += 1;
        }
        let nivel = r.try_get::<String, _>("nivel").unwrap_or_default().to_uppercase();
        match nivel.as_str() {
            "GN" => gn_count += 1,
            "GR" => gr_count += 1,
            "GL" => gl_count += 1,
            _ => {}
        }
        let raw_val: Value = r.try_get("raw_payload").unwrap_or_else(|_| json!({}));
        let raw = raw_val.as_object().cloned().unwrap_or_default();
        let op = detect_operator(
            &r.try_get::<String, _>("entidad").unwrap_or_default(),
            &r.try_get::<String, _>("nombre").unwrap_or_default(),
            &r.try_get::<String, _>("descripcion").unwrap_or_default(),
            &r.try_get::<String, _>("departamento").unwrap_or_default(),
            &r.try_get::<String, _>("provincia").unwrap_or_default(),
            &r.try_get::<String, _>("distrito").unwrap_or_default(),
            &nivel,
            &raw,
        );
        match op.get("tipo_prestador").or_else(|| op.get("category")).and_then(|v| v.as_str()) {
            Some("EPS") => eps_count += 1,
            Some("JASS") => jass_count += 1,
            Some("ATM") => atm_count += 1,
            _ => muni_count += 1,
        }
    }
    let en_ejecucion_count = (total_proj - cierre_count).max(0);
    let costo_total = if has_costo { Some(costo_sum) } else { None };
    let avance_prom = if av_cnt > 0 { Some(av_sum / av_cnt as f64) } else { None };

    // 2. Socio-demográfico
    let cp_stats = sqlx::query(
        "SELECT COUNT(*) AS total_ccpp, SUM(cp.poblacion)::bigint AS pob_total \
         FROM core_centropoblado cp \
         JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         WHERE LOWER(d.name) = LOWER($1)",
    )
    .bind(&dept)
    .fetch_one(&state.pool)
    .await?;

    let total_ccpp: i64 = cp_stats.try_get("total_ccpp").unwrap_or(0);
    let pob_total: Option<i64> = cp_stats.try_get("pob_total").ok().flatten();

    let ccpp_con_obra: i64 = sqlx::query_scalar(
        "SELECT COUNT(DISTINCT pcp.centro_poblado_id) \
         FROM core_projectcentropoblado pcp \
         JOIN core_investmentproject p ON pcp.project_id = p.id \
         JOIN core_centropoblado cp ON pcp.centro_poblado_id = cp.id \
         JOIN core_administrativeunit d ON cp.departamento_id = d.id \
         WHERE LOWER(d.name) = LOWER($1) AND p.active = true",
    )
    .bind(&dept)
    .fetch_one(&state.pool)
    .await
    .unwrap_or_else(|e| {
        tracing::warn!(error = %e, departamento = %dept, "department_summary_analytics: ccpp_con_obra query failed");
        0
    });
    let ccpp_huerfanos = (total_ccpp - ccpp_con_obra).max(0);

    // 3. Hidro-ambiental
    let ti_dept = sqlx::query(
        "SELECT ndwi, ndvi, precipitation_monthly_mm, wri_cls, cuenca_nombre \
         FROM core_territorialindicator WHERE level = 'DEPARTMENT' AND LOWER(name) = LOWER($1) LIMIT 1",
    )
    .bind(&dept)
    .fetch_optional(&state.pool)
    .await?;

    let (clean_cuenca, spatial_coverage_pct, cuenca_id, cuenca_code, ndwi_prom, ndvi_prom, precip_prom, wri_bivar) =
        if let Some(ti) = ti_dept {
            let cn: String = ti.try_get("cuenca_nombre").unwrap_or_default();
            (
                if cn.is_empty() { None } else { Some(format!("{cn} ({dept})")) },
                None,
                None,
                None,
                ti.try_get::<Option<f64>, _>("ndwi").ok().flatten(),
                ti.try_get::<Option<f64>, _>("ndvi").ok().flatten(),
                ti.try_get::<Option<f64>, _>("precipitation_monthly_mm").ok().flatten(),
                ti.try_get::<Option<i16>, _>("wri_cls").ok().flatten(),
            )
        } else {
            let cs = sqlx::query(
                "SELECT c.id, c.codigo_hydrosheds, c.nombre, c.bivar_cls, \
                 ROUND((ST_Area(ST_Intersection(d.geometry, c.geometry)) / NULLIF(ST_Area(d.geometry), 0) * 100)::numeric, 1)::float8 AS pct_dept \
                 FROM core_administrativeunit d \
                 JOIN core_cuenca c ON ST_Intersects(d.geometry, c.geometry) \
                 WHERE d.level = 'DEPARTMENT' AND LOWER(d.name) = LOWER($1) AND c.geometry IS NOT NULL AND d.geometry IS NOT NULL \
                 ORDER BY ST_Area(ST_Intersection(d.geometry, c.geometry)) DESC LIMIT 1",
            )
            .bind(&dept)
            .fetch_optional(&state.pool)
            .await
            .unwrap_or_else(|e| {
                tracing::warn!(error = %e, departamento = %dept, "department_summary_analytics: cuenca intersection query failed");
                None
            });

            let (cc, pct, cid, ccode, c_bivar) = if let Some(r) = cs {
                let raw_c: String = r.try_get("nombre").unwrap_or_default();
                if raw_c.is_empty() {
                    (None, None, None, None, None)
                } else {
                    static RE_PARENS: std::sync::LazyLock<regex::Regex> =
                        std::sync::LazyLock::new(|| {
                            regex::Regex::new(r"\s*\(.*?\)").expect("valid regex")
                        });
                    let mut cleaned = RE_PARENS.replace_all(&raw_c, "").trim().to_string();
                    if !cleaned.starts_with("Cuenca") {
                        cleaned = format!("Cuenca {cleaned}");
                    }
                    (
                        Some(format!("{cleaned} ({dept})")),
                        r.try_get::<Option<f64>, _>("pct_dept").ok().flatten(),
                        r.try_get::<Option<i64>, _>("id").ok().flatten(),
                        r.try_get::<Option<String>, _>("codigo_hydrosheds").ok().flatten(),
                        r.try_get::<Option<i16>, _>("bivar_cls").ok().flatten(),
                    )
                }
            } else {
                (None, None, None, None, None)
            };

            let env_rows = sqlx::query(
                "SELECT it.code, ROUND(AVG(iv.mean_value)::numeric, 3)::float8 AS val \
                 FROM catalog_indicatorvalue iv \
                 JOIN core_centropoblado cp ON iv.centro_poblado_id = cp.id \
                 JOIN core_administrativeunit d ON cp.departamento_id = d.id \
                 JOIN catalog_indicatortype it ON iv.indicator_type_id = it.id \
                 WHERE LOWER(d.name) = LOWER($1) AND it.code IN ('ndwi', 'ndvi', 'precipitation_monthly_mm', 'aqueduct_bivar_cls') \
                 GROUP BY it.code",
            )
            .bind(&dept)
            .fetch_all(&state.pool)
            .await
            .unwrap_or_else(|e| {
                tracing::warn!(error = %e, departamento = %dept, "department_summary_analytics: catalog_indicatorvalue query failed");
                Vec::new()
            });

            let mut env_map: HashMap<String, f64> = HashMap::new();
            for er in env_rows {
                if let (Ok(code), Ok(Some(val))) = (er.try_get::<String, _>("code"), er.try_get::<Option<f64>, _>("val")) {
                    if val.is_finite() {
                        env_map.insert(code, val);
                    }
                }
            }
            let wri = env_map
                .get("aqueduct_bivar_cls")
                .map(|v| v.round() as i16)
                .or(c_bivar);
            (
                cc,
                pct,
                cid,
                ccode,
                env_map.get("ndwi").copied(),
                env_map.get("ndvi").copied(),
                env_map.get("precipitation_monthly_mm").copied(),
                wri,
            )
        };

    let ndwi_lbl = ndwi_prom.map(|v| {
        if v > 0.15 { "Humedad Hídrica Favorable" }
        else if v >= 0.0 { "Humedad Moderada / En Observación" }
        else { "Déficit Hídrico Severo (Captaciones en Riesgo)" }
    });
    let ndvi_lbl = ndvi_prom.map(|v| {
        if v > 0.60 { "Cobertura Vegetal Densa y Favorable" }
        else if v >= 0.35 { "Cobertura Vegetal Moderada" }
        else { "Baja Cobertura Vegetal / Suelo Árido" }
    });
    let wri_lbl = wri_bivar.map(|w| {
        if w >= 13 { format!("Clase {w}/16 (Estrés Extremo)") }
        else if w >= 8 { format!("Clase {w}/16 (Estrés Moderado)") }
        else { format!("Clase {w}/16 (Bajo Estrés Hídrico)") }
    });

    let costo_millones = costo_total.map(|c| round1(c / 1_000_000.0));
    let avance_out = avance_prom.map(round1);
    let cuenca_txt = clean_cuenca.as_deref().unwrap_or("cuenca sin dato");
    let cobertura_txt = spatial_coverage_pct
        .map(|p| format!("{p}% territorio"))
        .unwrap_or_else(|| "cobertura sin dato".into());
    let costo_txt = costo_millones
        .map(|m| format!("S/ {m:.1}M"))
        .unwrap_or_else(|| "costo sin dato".into());
    let prioridad = if total_ccpp == 0 {
        None
    } else if ccpp_huerfanos > 200 {
        Some("ALTA")
    } else {
        Some("MEDIA")
    };

    // 4. Servicio detalle from rollup
    let rollup_res = compute_territorial_rollup(&state.pool, "DEPARTMENT", &dept, &params).await?;
    let servicio_detalle = rollup_res.as_ref().and_then(|r| r.get("servicio")).cloned();
    let deficit_agua_val = servicio_detalle
        .as_ref()
        .and_then(|s| s.get("agua_sin_red"))
        .and_then(|a| a.get("value"))
        .and_then(|v| v.as_f64());
    let deficit_saneamiento_val = servicio_detalle
        .as_ref()
        .and_then(|s| s.get("desague_sin_red"))
        .and_then(|d| d.get("value"))
        .and_then(|v| v.as_f64());

    Ok(Json(json!({
        "departamento": dept,
        "inversiones": {
            "total_proyectos": total_proj,
            "costo_total": costo_total,
            "costo_total_display": if costo_millones.is_some() { Some(&costo_txt) } else { None },
            "avance_promedio": avance_out,
            "con_cierre": cierre_count,
            "en_ejecucion": en_ejecucion_count,
            "por_nivel": {"GN": gn_count, "GR": gr_count, "GL": gl_count},
            "por_operador": {"EPS": eps_count, "JASS": jass_count, "ATM": atm_count, "MUNI": muni_count},
        },
        "socio_brechas": {
            "poblacion_total": pob_total,
            "total_ccpp": total_ccpp,
            "ccpp_con_obra": ccpp_con_obra,
            "ccpp_huerfanos": ccpp_huerfanos,
            "deficit_agua_promedio": deficit_agua_val,
            "deficit_saneamiento_promedio": deficit_saneamiento_val,
            "nbi_promedio": Value::Null,
            "prioridad_social": prioridad,
            "servicio_detalle": servicio_detalle,
        },
        "servicio_detalle": servicio_detalle,
        "hidro_ambiental": {
            "cuenca_principal": clean_cuenca,
            "cuenca_id": cuenca_id,
            "cuenca_codigo_hydrosheds": cuenca_code,
            "cuenca_cobertura_pct": spatial_coverage_pct,
            "wri_bivar_clase": wri_bivar,
            "wri_estres_label": wri_lbl,
            "ndwi_promedio": ndwi_prom.map(|v| (v * 1000.0).round() / 1000.0),
            "ndwi_label": ndwi_lbl,
            "ndvi_promedio": ndvi_prom.map(|v| (v * 1000.0).round() / 1000.0),
            "ndvi_label": ndvi_lbl,
            "gpm_lluvia_promedio": precip_prom.map(round1),
        },
        "diagnostico_estrategico": format!(
            "{dept} registra {total_proj} obras de saneamiento activas por {costo_txt} ({cobertura_txt} en {cuenca_txt}). Se identifican {ccpp_huerfanos} CCPP huérfanos con alta brecha de acceso que demandan formulación de proyectos en Invierte.pe."
        )
    })))
}
