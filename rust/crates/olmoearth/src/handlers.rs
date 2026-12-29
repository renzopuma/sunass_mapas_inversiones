use crate::common::{
    all_view_keys, bytes_response, bytes_response_precompressed, canonical_kpi_level,
    canonical_view, compress_gzip_if_registered, department_map, get_query_params, is_t2_view,
    json_error, json_response, macro_by_department, normalize, primary_views, round2, sha256_etag,
    t2_department_from_id, t2_geojson_fallback_enabled, t2_metadata_file, t2_postgis_enabled,
    title_case, AppState, API_VERSION, T2_VIEW_IDS, VALID_INVERSION_LEVELS, VALID_MACROS,
    VALID_METRIC_LEVELS,
};
use crate::inversiones::{
    build_kpi_inversiones, payload_inversiones_nodo, resolve_inversiones_agg,
};
use crate::rainfall::{
    active_geometry_version, alert_state, canonical_index_code, latest_observed_date,
    query_rainfall_rows, severity_for_state, ALERT_WINDOWS, RAIN_INDEX_ALIASES, RAIN_LEVELS,
};
use crate::t2::{
    active_t2_geometry_version, aggregate_t2_territorio, build_layer_payload, get_brechas_censo,
    load_t2_props_list, macro_summaries, matches_scope, metadata_for, n1_parent_of_n1_5,
    population_quality, prepare_feature_list, read_captured_index, read_geojson,
    requested_department, requested_eje, requested_macro, requested_n1, requested_n1_5,
    requested_unidad, resolve_region_scope, search_index, summary_feature,
    t2_ccpp_assignment_where, t2_feature_source, t2_properties, unit_summaries, voronoi_quality,
};
use axum::{
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::{Duration, NaiveDate};
use serde_json::{json, Map, Value};
use sqlx::{PgPool, Row};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::OnceLock;
use std::time::{Duration as StdDuration, Instant};
use tokio::sync::RwLock;

const CACHE_TTL_SECS: u64 = 1800;

static METADATA_CACHE: OnceLock<RwLock<Option<(Instant, Value)>>> = OnceLock::new();
static EXECUTIVE_CACHE: OnceLock<RwLock<HashMap<String, (Instant, Value)>>> = OnceLock::new();
static KPIS_CACHE: OnceLock<RwLock<HashMap<String, (Instant, Value)>>> = OnceLock::new();
static KPIS_REFRESHING: OnceLock<std::sync::Mutex<HashSet<String>>> = OnceLock::new();
static SEARCH_INDEX_CACHE: OnceLock<RwLock<Option<(Instant, Vec<u8>, Option<Vec<u8>>, String)>>> =
    OnceLock::new();

pub async fn prewarm_caches(pool: PgPool) {
    let p1 = pool.clone();
    let p2 = pool.clone();
    let p3 = pool.clone();
    let p4 = pool.clone();
    let _ = tokio::join!(
        compute_olmoearth_metadata(&p1),
        compute_olmoearth_executive(&p2, None, None, None),
        compute_olmoearth_kpis(&p3, "nacional", "PERU", true, true),
        compute_olmoearth_kpis(&p4, "nacional", "PERU", false, true),
    );
}

fn non_empty_prop_str<'a>(props: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    props
        .get(key)
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
}

fn resolve_t2_nombre(props: &Map<String, Value>, fallback_id: &str) -> String {
    non_empty_prop_str(props, "nombre")
        .or_else(|| non_empty_prop_str(props, "name"))
        .or_else(|| non_empty_prop_str(props, "etiqueta"))
        .unwrap_or(fallback_id)
        .to_string()
}

fn ensure_t2_feature_nombres(features: &mut [Value]) {
    for feat in features.iter_mut() {
        let Some(props) = feat.get_mut("properties").and_then(|v| v.as_object_mut()) else {
            continue;
        };
        if non_empty_prop_str(props, "nombre").is_some() {
            continue;
        }
        let id_nodo = non_empty_prop_str(props, "id_nodo")
            .unwrap_or("")
            .to_string();
        if id_nodo.is_empty() {
            continue;
        }
        let nom = resolve_t2_nombre(props, &id_nodo);
        props.insert("nombre".to_string(), Value::String(nom));
    }
}

/// Serves `/api/olmoearth/search-index/`: lightweight N1 & N1.5 node index without geometries.
pub async fn olmoearth_search_index(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Response {
    let cache = SEARCH_INDEX_CACHE.get_or_init(|| RwLock::new(None));
    {
        let guard = cache.read().await;
        if let Some((ts, raw, gzip, etag)) = guard.as_ref() {
            if ts.elapsed() < StdDuration::from_secs(CACHE_TTL_SECS) {
                return bytes_response_precompressed(
                    &headers,
                    raw,
                    gzip.as_deref(),
                    etag,
                    "application/json; charset=utf-8",
                );
            }
        }
    }

    let (n1_rows, n1_5_rows) = tokio::join!(
        load_t2_props_list(&state.pool, "t2-n1"),
        load_t2_props_list(&state.pool, "t2-n1_5"),
    );

    let mut items: Vec<Value> = Vec::with_capacity(n1_rows.len() + n1_5_rows.len());

    for props in &n1_rows {
        let Some(id_nodo) = non_empty_prop_str(props, "id_nodo") else {
            continue;
        };
        let nombre = resolve_t2_nombre(props, id_nodo);
        let n1_canonico = non_empty_prop_str(props, "n1_canonico").unwrap_or(id_nodo);
        items.push(json!({
            "id_nodo": id_nodo,
            "nombre": nombre,
            "departamento": props.get("departamento").cloned().unwrap_or(Value::Null),
            "macro": props.get("macro").cloned().unwrap_or(Value::Null),
            "n1_canonico": n1_canonico,
            "n_ccpp": props.get("n_ccpp").cloned().unwrap_or_else(|| json!(0)),
            "nivel": "n1",
        }));
    }

    for props in &n1_5_rows {
        let Some(id_nodo) = non_empty_prop_str(props, "id_nodo") else {
            continue;
        };
        let nombre = resolve_t2_nombre(props, id_nodo);
        let n1_canonico = n1_parent_of_n1_5(props);
        items.push(json!({
            "id_nodo": id_nodo,
            "nombre": nombre,
            "departamento": props.get("departamento").cloned().unwrap_or(Value::Null),
            "macro": props.get("macro").cloned().unwrap_or(Value::Null),
            "n1_canonico": n1_canonico,
            "n_ccpp": props.get("n_ccpp").cloned().unwrap_or_else(|| json!(0)),
            "nivel": "n1_5",
        }));
    }

    let raw = serde_json::to_vec(&Value::Array(items)).unwrap_or_else(|_| b"[]".to_vec());
    let etag = sha256_etag(&raw);
    let gzip = compress_gzip_if_registered(&raw);

    {
        let mut guard = cache.write().await;
        *guard = Some((Instant::now(), raw.clone(), gzip.clone(), etag.clone()));
    }

    bytes_response_precompressed(
        &headers,
        &raw,
        gzip.as_deref(),
        &etag,
        "application/json; charset=utf-8",
    )
}

pub async fn olmoearth_voronoi_captured(
    Path(id_ccpp): Path<String>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let clean_id = id_ccpp.trim();
    let Some(index) = read_captured_index() else {
        return json_error(
            StatusCode::NOT_FOUND,
            &format!("Celda Voronoi con id_ccpp '{clean_id}' no encontrada."),
            None,
        );
    };
    let Some(data_obj) = index.get(clean_id).and_then(|v| v.as_object()) else {
        return json_error(
            StatusCode::NOT_FOUND,
            &format!("Celda Voronoi con id_ccpp '{clean_id}' no encontrada."),
            None,
        );
    };

    let params = get_query_params(uri.query());
    let limit: Option<usize> = match params.get("limit").and_then(|v| v.first()) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) if v >= 1 => Some(v as usize),
            Ok(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'limit' debe ser un número entero mayor a 0.",
                    None,
                )
            }
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'limit' debe ser un número entero.",
                    None,
                )
            }
        },
        None => None,
    };
    let offset: usize = match params.get("offset").and_then(|v| v.first()) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) if v >= 0 => v as usize,
            Ok(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'offset' debe ser un número entero mayor o igual a 0.",
                    None,
                )
            }
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'offset' debe ser un número entero.",
                    None,
                )
            }
        },
        None => 0,
    };

    let empty_vec = Vec::new();
    let all_puntos = data_obj
        .get("puntos")
        .and_then(|v| v.as_array())
        .unwrap_or(&empty_vec);
    let total_count = data_obj
        .get("ccpp_capturados_total")
        .and_then(|v| v.as_u64())
        .map(|u| u as usize)
        .unwrap_or(all_puntos.len());

    let sliced_puntos: Vec<Value> = match limit {
        Some(l) => all_puntos.iter().skip(offset).take(l).cloned().collect(),
        None => all_puntos.iter().skip(offset).cloned().collect(),
    };

    let mut payload = data_obj.clone();
    payload.insert("total".to_string(), json!(total_count));
    payload.insert(
        "limit".to_string(),
        json!(limit.unwrap_or(all_puntos.len())),
    );
    payload.insert("offset".to_string(), json!(offset));
    payload.insert("puntos_count".to_string(), json!(sliced_puntos.len()));
    payload.insert(
        "truncated".to_string(),
        json!(offset + sliced_puntos.len() < total_count),
    );
    payload.insert("puntos".to_string(), Value::Array(sliced_puntos));

    json_response(
        &headers,
        &Value::Object(payload),
        "application/json; charset=utf-8",
    )
}

pub async fn olmoearth_metadata(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Response {
    let payload = compute_olmoearth_metadata(&state.pool).await;
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

pub async fn compute_olmoearth_metadata(pool: &PgPool) -> Value {
    let cache = METADATA_CACHE.get_or_init(|| RwLock::new(None));
    {
        let guard = cache.read().await;
        if let Some((ts, ref val)) = *guard {
            if ts.elapsed() < StdDuration::from_secs(CACHE_TTL_SECS) {
                return val.clone();
            }
        }
    }

    let mut views = Vec::new();
    for &v in primary_views() {
        if let Ok(m) = metadata_for(pool, v).await {
            views.push(m);
        }
    }

    let vq = voronoi_quality();
    let pq = population_quality();
    let eje_count = read_geojson("eje", false)
        .ok()
        .and_then(|d| d.get("features").and_then(|v| v.as_array()).map(|a| a.len()))
        .unwrap_or(0);
    let point_count = vq.get("point_count").and_then(|v| v.as_i64()).unwrap_or(0);
    let districts = pq.get("districts").and_then(|v| v.as_i64()).unwrap_or(0);
    let districts_wo = pq
        .get("districts_without_population")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let axes_wo = pq
        .get("axes_without_population")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);

    let mut quality_alerts: Vec<Value> = vec![
        json!(format!(
            "La salida nacional tiene {eje_count} ejes y {point_count} CCPP/Voronoi."
        )),
        json!(format!(
            "La población distrital está reconciliada para {districts} distritos vigentes; distritos en cero: {districts_wo}."
        )),
    ];
    if axes_wo > 0 {
        quality_alerts.push(json!(format!(
            "Hay {axes_wo} ejes con población cero; revisar la fuente."
        )));
    } else {
        quality_alerts.push(json!(format!(
            "Los {eje_count} ejes tienen población territorial positiva."
        )));
    }
    if let Some(warnings) = vq.get("warnings").and_then(|v| v.as_array()) {
        quality_alerts.extend(warnings.iter().cloned());
    }

    let mut t2_views = Vec::new();
    for &tv in T2_VIEW_IDS {
        if let Ok(m) = metadata_for(pool, tv).await {
            t2_views.push(m);
        }
    }

    let t2_meta = t2_metadata_file();
    let t2_metadata_block = if t2_views.is_empty() {
        json!({})
    } else {
        json!({
            "hash_salida": t2_meta.get("hash_salida").cloned().unwrap_or(Value::Null),
            "particion_version": t2_meta.get("particion_version").cloned().unwrap_or(Value::Null),
            "canonicalizacion": t2_meta.get("canonicalizacion").cloned().unwrap_or_else(|| json!({})),
            "postgis_primary": t2_postgis_enabled(),
            "n2_navigation": "internal_only",
        })
    };

    let departments: Vec<String> = department_map()
        .values()
        .map(|s| (*s).to_string())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();

    let payload = json!({
        "dataset": "OlmoEarth · capas territoriales versionadas",
        "api_version": API_VERSION,
        "views": views,
        "t2_views": t2_views,
        "t2_metadata": t2_metadata_block,
        "departments": departments,
        "macros": VALID_MACROS,
        "macro_summaries": macro_summaries(),
        "quality_alerts": quality_alerts,
        "voronoi_quality": vq,
        "unit_summaries": unit_summaries(pool).await,
        "search_index": search_index(),
        "aggregation": "Solo se muestran atributos y conteos de features presentes en los archivos; no se calcula un score nuevo.",
    });
    let mut guard = cache.write().await;
    *guard = Some((Instant::now(), payload.clone()));
    payload
}

pub async fn olmoearth_executive(
    State(state): State<AppState>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let params = get_query_params(uri.query());
    let department = match requested_department(&params) {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let macro_val = match requested_macro(&params) {
        Ok(m) => m,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let eje = match requested_eje(&params) {
        Ok(e) => e,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };

    let payload = compute_olmoearth_executive(&state.pool, department, macro_val, eje).await;
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

pub async fn compute_olmoearth_executive(
    pool: &PgPool,
    department: Option<String>,
    macro_val: Option<String>,
    eje: Option<i32>,
) -> Value {
    let cache_key = format!(
        "{}|{}|{}",
        department.as_deref().unwrap_or(""),
        macro_val.as_deref().unwrap_or(""),
        eje.map(|v| v.to_string()).unwrap_or_default()
    );
    let cache = EXECUTIVE_CACHE.get_or_init(|| RwLock::new(HashMap::new()));
    {
        let guard = cache.read().await;
        if let Some((ts, val)) = guard.get(&cache_key) {
            if ts.elapsed() < StdDuration::from_secs(CACHE_TTL_SECS) {
                return val.clone();
            }
        }
    }

    let mut views = Map::new();
    for &view in primary_views() {
        let Some(def) = crate::common::view_definition(view) else {
            continue;
        };
        let Ok(source) = read_geojson(view, false) else {
            continue;
        };
        let empty = Vec::new();
        let src_feats = source
            .get("features")
            .and_then(|v| v.as_array())
            .unwrap_or(&empty);
        let filtered: Vec<&Value> = src_feats
            .iter()
            .filter(|f| {
                matches_scope(
                    f,
                    view,
                    department.as_deref(),
                    macro_val.as_deref(),
                    eje,
                    None,
                    None,
                )
            })
            .collect();
        let meta = metadata_for(pool, view).await.ok();
        let props = meta
            .as_ref()
            .and_then(|m| m.get("properties"))
            .cloned()
            .unwrap_or_else(|| json!([]));
        let feat_summaries: Vec<Value> = if view == "eje" {
            filtered.iter().map(|f| summary_feature(f, view)).collect()
        } else {
            Vec::new()
        };
        views.insert(
            view.to_string(),
            json!({
                "view": view,
                "label": def.label,
                "total": filtered.len(),
                "source_total": src_feats.len(),
                "properties": props,
                "missing_metrics": def.missing_metrics,
                "features": feat_summaries,
            }),
        );
    }

    let all_macros = macro_summaries();
    let filtered_macros: Vec<Value> = if let Some(ref m_req) = macro_val {
        all_macros
            .into_iter()
            .filter(|m| m.get("macro").and_then(|v| v.as_str()) == Some(m_req.as_str()))
            .collect()
    } else if let Some(ref dep_req) = department {
        if let Some(&dep_macro) = macro_by_department().get(dep_req.as_str()) {
            all_macros
                .into_iter()
                .filter(|m| m.get("macro").and_then(|v| v.as_str()) == Some(dep_macro))
                .collect()
        } else {
            all_macros
        }
    } else {
        all_macros
    };

    let all_units = unit_summaries(pool).await;
    let filtered_units: Vec<Value> = if let Some(ref dep_req) = department {
        all_units
            .into_iter()
            .filter(|u| u.get("departamento").and_then(|v| v.as_str()) == Some(dep_req.as_str()))
            .collect()
    } else if let Some(ref m_req) = macro_val {
        all_units
            .into_iter()
            .filter(|u| u.get("macro").and_then(|v| v.as_str()) == Some(m_req.as_str()))
            .collect()
    } else {
        all_units
    };

    let mut voronoi_summaries = Vec::new();
    if let Ok(v_src) = read_geojson("voronoi-pc", false) {
        if let Some(feats) = v_src.get("features").and_then(|v| v.as_array()) {
            for feat in feats {
                if !matches_scope(
                    feat,
                    "voronoi-pc",
                    department.as_deref(),
                    macro_val.as_deref(),
                    eje,
                    None,
                    None,
                ) {
                    continue;
                }
                let empty = Map::new();
                let p = feat
                    .get("properties")
                    .and_then(|v| v.as_object())
                    .unwrap_or(&empty);
                voronoi_summaries.push(json!({
                    "id_ccpp": p.get("id_ccpp").cloned().unwrap_or(Value::Null),
                    "nombre_ccpp": p.get("nombre_ccpp").cloned().unwrap_or(Value::Null),
                    "departamento": p.get("departamento").cloned().unwrap_or(Value::Null),
                    "provincia": p.get("provincia").cloned().unwrap_or(Value::Null),
                    "distrito": p.get("distrito").cloned().unwrap_or(Value::Null),
                    "eje_olmo": p.get("eje_olmo").cloned().unwrap_or(Value::Null),
                    "macro_distrito": p.get("macro_distrito").cloned().unwrap_or(Value::Null),
                    "categoria_semilla": p.get("categoria_semilla").cloned().unwrap_or(Value::Null),
                    "poblacion": p.get("poblacion").cloned().unwrap_or(Value::Null),
                    "ccpp_capturados_total": p.get("ccpp_capturados_total").cloned().unwrap_or(Value::Null),
                    "poblacion_area_influencia": p.get("poblacion_area_influencia").cloned().unwrap_or(Value::Null),
                }));
            }
        }
    }

    let payload = json!({
        "type": "OlmoEarthExecutiveSummary",
        "department": department,
        "macro": macro_val,
        "eje": eje,
        "views": views,
        "macro_summaries": filtered_macros,
        "unit_summaries": filtered_units,
        "voronoi_summaries": voronoi_summaries,
        "aggregation": "conteo de features y atributos existentes; sin score agregado nuevo",
    });
    let mut guard = cache.write().await;
    guard.insert(cache_key, (Instant::now(), payload.clone()));
    payload
}

pub async fn olmoearth_layer(
    State(state): State<AppState>,
    Path(view): Path<String>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let Some(mut canonical) = canonical_view(&view) else {
        let mut ex = Map::new();
        ex.insert("allowed_views".to_string(), json!(all_view_keys()));
        return json_error(StatusCode::NOT_FOUND, "Vista no disponible.", Some(ex));
    };

    let params = get_query_params(uri.query());
    if canonical == "macro"
        && params
            .get("agrupacion")
            .and_then(|v| v.first())
            .map(|s| s.as_str())
            == Some("poligonos")
    {
        canonical = "macros";
    }

    let mut department = match requested_department(&params) {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let macro_val = match requested_macro(&params) {
        Ok(m) => m,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let unidad = match requested_unidad(&params) {
        Ok(u) => u,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    if let (Some(ref d), Some(ref u)) = (&department, &unidad) {
        if normalize(d) != normalize(u) {
            return json_error(
                StatusCode::BAD_REQUEST,
                "Los filtros departamento y unidad deben referirse a la misma unidad.",
                None,
            );
        }
    }
    department = department.or(unidad);

    let n1 = match requested_n1(&params) {
        Ok(v) => v,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let n1_5 = match requested_n1_5(&params) {
        Ok(v) => v,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };

    if let Some(ref n1_val) = n1 {
        if canonical != "t2-n1_5" && canonical != "t2-n2" {
            return json_error(
                StatusCode::BAD_REQUEST,
                "El filtro n1 solo está disponible para las capas t2-n1_5 y t2-n2.",
                None,
            );
        }
        let Some(inferred) = t2_department_from_id(n1_val) else {
            return json_error(
                StatusCode::BAD_REQUEST,
                "El parámetro n1 no corresponde a una unidad territorial válida.",
                None,
            );
        };
        if let Some(ref d) = department {
            if normalize(d) != normalize(inferred) {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro n1 no es consistente con el departamento especificado.",
                    None,
                );
            }
        }
        department = department.or_else(|| Some(inferred.to_string()));
        if let (Some(ref m), Some(dept_str)) = (&macro_val, &department) {
            if let Some(&dm) = macro_by_department().get(dept_str.as_str()) {
                if normalize(m) != normalize(dm) {
                    return json_error(
                        StatusCode::BAD_REQUEST,
                        "El parámetro n1 no es consistente con la macro especificada.",
                        None,
                    );
                }
            }
        }
    }

    if let Some(ref n15_val) = n1_5 {
        if canonical != "t2-n2" {
            return json_error(
                StatusCode::BAD_REQUEST,
                "El filtro n1_5 solo está disponible para la capa t2-n2.",
                None,
            );
        }
        let Some(inferred) = t2_department_from_id(n15_val) else {
            return json_error(
                StatusCode::BAD_REQUEST,
                "El parámetro n1_5 no corresponde a una unidad territorial válida.",
                None,
            );
        };
        if let Some(ref d) = department {
            if normalize(d) != normalize(inferred) {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro n1_5 no es consistente con el departamento especificado.",
                    None,
                );
            }
        }
        department = department.or_else(|| Some(inferred.to_string()));
        if let (Some(ref m), Some(dept_str)) = (&macro_val, &department) {
            if let Some(&dm) = macro_by_department().get(dept_str.as_str()) {
                if normalize(m) != normalize(dm) {
                    return json_error(
                        StatusCode::BAD_REQUEST,
                        "El parámetro n1_5 no es consistente con la macro especificada.",
                        None,
                    );
                }
            }
        }
    }

    let simplified = params
        .get("representacion")
        .and_then(|v| v.first())
        .map(|s| s.as_str())
        != Some("original");

    if is_t2_view(canonical) {
        if let Some(active_ver) = active_t2_geometry_version(&state.pool, canonical).await {
            let key = (
                canonical.to_string(),
                active_ver.clone(),
                department.clone(),
                macro_val.clone(),
                simplified,
                n1.clone(),
                n1_5.clone(),
            );
            if let Ok(guard) = state.caches.t2_layers.read() {
                if let Some((body, gzip, etag)) = guard.get(&key) {
                    return bytes_response_precompressed(
                        &headers,
                        body,
                        gzip.as_deref(),
                        etag,
                        "application/geo+json; charset=utf-8",
                    );
                }
            }
            match t2_feature_source(
                &state.pool,
                canonical,
                simplified,
                department.as_deref(),
                macro_val.as_deref(),
                n1.as_deref(),
                n1_5.as_deref(),
            )
            .await
            {
                Ok((raw_feats, source_meta)) => {
                    let mut prepared = prepare_feature_list(canonical, &raw_feats);
                    ensure_t2_feature_nombres(&mut prepared);
                    match build_layer_payload(
                        canonical,
                        department.as_deref(),
                        macro_val.as_deref(),
                        n1.as_deref(),
                        n1_5.as_deref(),
                        &prepared,
                        &source_meta,
                    ) {
                        Ok((body, etag)) => {
                            let gzip = compress_gzip_if_registered(&body);
                            if let Ok(mut guard) = state.caches.t2_layers.write() {
                                guard.insert(key, (body.clone(), gzip.clone(), etag.clone()));
                            }
                            return bytes_response_precompressed(
                                &headers,
                                &body,
                                gzip.as_deref(),
                                &etag,
                                "application/geo+json; charset=utf-8",
                            );
                        }
                        Err(msg) => {
                            return json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None)
                        }
                    }
                }
                Err(msg) => return json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None),
            }
        } else {
            match t2_feature_source(
                &state.pool,
                canonical,
                simplified,
                department.as_deref(),
                macro_val.as_deref(),
                n1.as_deref(),
                n1_5.as_deref(),
            )
            .await
            {
                Ok((raw_feats, source_meta)) => {
                    let mut prepared = prepare_feature_list(canonical, &raw_feats);
                    ensure_t2_feature_nombres(&mut prepared);
                    match build_layer_payload(
                        canonical,
                        department.as_deref(),
                        macro_val.as_deref(),
                        n1.as_deref(),
                        n1_5.as_deref(),
                        &prepared,
                        &source_meta,
                    ) {
                        Ok((body, etag)) => {
                            return bytes_response(
                                &headers,
                                body,
                                &etag,
                                "application/geo+json; charset=utf-8",
                            )
                        }
                        Err(msg) => {
                            return json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None)
                        }
                    }
                }
                Err(msg) => return json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None),
            }
        }
    }

    let key = (
        canonical.to_string(),
        department.clone(),
        macro_val.clone(),
        simplified,
        n1.clone(),
        n1_5.clone(),
    );
    if let Ok(guard) = state.caches.non_t2_layers.read() {
        if let Some((body, etag)) = guard.get(&key) {
            return bytes_response(
                &headers,
                body.clone(),
                etag,
                "application/geo+json; charset=utf-8",
            );
        }
    }

    let data = match read_geojson(canonical, simplified) {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None),
    };
    let raw_feats = data
        .get("features")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let prepared = prepare_feature_list(canonical, &raw_feats);
    let mut source_meta = Map::new();
    source_meta.insert("data_source".to_string(), json!("geojson-cache"));
    source_meta.insert("fallback".to_string(), json!(false));
    source_meta.insert("fallback_reason".to_string(), Value::Null);
    source_meta.insert("geometry_versions".to_string(), json!([]));

    match build_layer_payload(
        canonical,
        department.as_deref(),
        macro_val.as_deref(),
        n1.as_deref(),
        n1_5.as_deref(),
        &prepared,
        &source_meta,
    ) {
        Ok((body, etag)) => {
            if let Ok(mut guard) = state.caches.non_t2_layers.write() {
                guard.insert(key, (body.clone(), etag.clone()));
            }
            bytes_response(
                &headers,
                body,
                &etag,
                "application/geo+json; charset=utf-8",
            )
        }
        Err(msg) => json_error(StatusCode::SERVICE_UNAVAILABLE, &msg, None),
    }
}

pub async fn olmoearth_metrics(
    State(state): State<AppState>,
    Path((nivel, id_entidad)): Path<(String, String)>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let clean_nivel = nivel.trim().to_ascii_lowercase();
    if !VALID_METRIC_LEVELS.contains(&clean_nivel.as_str()) {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(VALID_METRIC_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            &format!("Nivel territorial '{clean_nivel}' no válido."),
            Some(ex),
        );
    }

    let params = get_query_params(uri.query());
    let variable = params
        .get("variable")
        .and_then(|v| v.first())
        .map(String::as_str)
        .unwrap_or("precipitacion_mensual_mm");
    let desde = params.get("desde").and_then(|v| v.first()).map(String::as_str);
    let hasta = params.get("hasta").and_then(|v| v.first()).map(String::as_str);
    let frecuencia = params
        .get("frecuencia")
        .and_then(|v| v.first())
        .map(String::as_str)
        .unwrap_or("mensual");

    let t2_level = match clean_nivel.as_str() {
        "macro" | "macros" => "t2-macro",
        "region" | "departamento" => "t2-region",
        other => other,
    };
    let var_lower = variable.to_ascii_lowercase();
    let is_daily_rain = RAIN_INDEX_ALIASES.contains(&var_lower.as_str())
        && canonical_index_code(var_lower.as_str()) == "rainfall"
        && RAIN_LEVELS.contains(&t2_level);

    if is_daily_rain {
        let parse_opt_date = |raw: Option<&str>, name: &str| -> Result<Option<NaiveDate>, String> {
            let Some(s) = raw else { return Ok(None) };
            let t = s.trim();
            if t.is_empty() || matches!(t.to_ascii_lowercase().as_str(), "latest" | "null") {
                return Ok(None);
            }
            let p: String = t.chars().take(10).collect();
            NaiveDate::parse_from_str(&p, "%Y-%m-%d")
                .map(Some)
                .map_err(|_| format!("{name} debe tener formato YYYY-MM-DD."))
        };

        let mut date_from = match parse_opt_date(desde, "desde") {
            Ok(d) => d,
            Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
        };
        let mut date_to = match parse_opt_date(hasta, "hasta") {
            Ok(d) => d,
            Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
        };

        if date_from.is_none() || date_to.is_none() {
            let latest_date = sqlx::query_scalar::<_, NaiveDate>(
                "SELECT observed_date FROM catalog_territorialrainfalldaily
                 WHERE level = $1 AND node_id = $2 ORDER BY observed_date DESC LIMIT 1",
            )
            .bind(t2_level)
            .bind(&id_entidad)
            .fetch_optional(&state.pool)
            .await
            .ok()
            .flatten();
            if let Some(ld) = latest_date {
                date_to = Some(ld);
                date_from = Some(ld - Duration::days(30));
            }
        }

        if let (Some(df), Some(dt)) = (date_from, date_to) {
            if df > dt {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "desde no puede ser posterior a hasta.",
                    None,
                );
            }
            let node_ids = vec![id_entidad.clone()];
            let idx_codes = [canonical_index_code("rainfall")];
            let (rain_res, brechas) = tokio::join!(
                query_rainfall_rows(
                    &state.pool,
                    t2_level,
                    df,
                    dt,
                    &idx_codes,
                    None,
                    None,
                    None,
                    Some(&node_ids),
                    None,
                    None,
                    None,
                ),
                get_brechas_censo(&state.pool, &clean_nivel, &id_entidad),
            );
            let (rows, unavailable_reason) = match rain_res {
                Ok((r, note)) => (r, note),
                Err(e) => (Vec::new(), Some(e)),
            };
            let series: Vec<Value> = rows.iter().map(|r| r.to_payload()).collect();
            let values: Vec<f64> = series
                .iter()
                .filter_map(|s| s.get("value_mm").and_then(|v| v.as_f64()))
                .collect();
            let resumen = if values.is_empty() {
                json!({
                    "media": null,
                    "min": null,
                    "max": null,
                    "n_registros": series.len(),
                })
            } else {
                let sum: f64 = values.iter().sum();
                let min = values.iter().copied().fold(f64::INFINITY, f64::min);
                let max = values.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                json!({
                    "media": sum / values.len() as f64,
                    "min": min,
                    "max": max,
                    "n_registros": series.len(),
                })
            };
            let mut msg = if series.is_empty() {
                "No hay filas diarias publicadas; no se inventaron datos PISCO-SENAMHI.".to_string()
            } else {
                "Resultados diarios publicados desde TerritorialRainfallDaily.".to_string()
            };
            if let Some(reason) = unavailable_reason {
                msg = format!("{msg} {reason}");
            }
            let payload = json!({
                "nivel": clean_nivel,
                "id": id_entidad,
                "variable": variable,
                "unidad": "mm",
                "fuente": "PISCO-SENAMHI / CHIRPS",
                "frecuencia": "diaria",
                "periodo": {
                    "desde": df.format("%Y-%m-%d").to_string(),
                    "hasta": dt.format("%Y-%m-%d").to_string(),
                },
                "series": series,
                "resumen": resumen,
                "disponible": !series.is_empty(),
                "available": !series.is_empty(),
                "brechas_censo_2017": brechas,
                "mensaje": msg,
            });
            return json_response(&headers, &payload, "application/json; charset=utf-8");
        }
    }

    let brechas = get_brechas_censo(&state.pool, &clean_nivel, &id_entidad).await;
    let unidad = if variable.contains("precipitacion") || variable.contains("lluvia") {
        Some("mm")
    } else {
        None
    };
    let payload = json!({
        "nivel": clean_nivel,
        "id": id_entidad,
        "variable": variable,
        "unidad": unidad,
        "fuente": "SENAMHI / CHIRPS / ANA / SUNASS",
        "frecuencia": frecuencia,
        "periodo": {
            "desde": desde,
            "hasta": hasta,
        },
        "series": [],
        "resumen": {
            "media": null,
            "min": null,
            "max": null,
            "n_registros": 0,
        },
        "brechas_censo_2017": brechas,
        "disponible": false,
        "available": false,
        "mensaje": "Contrato mínimo para series temporales e indicadores ambientales (lluvias, índices, déficit) preparado para integración de fuentes físicas y climáticas.",
    });
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

pub async fn olmoearth_inversiones(
    State(state): State<AppState>,
    Path((nivel, id_entidad)): Path<(String, String)>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let clean_nivel = nivel.trim().to_ascii_lowercase();
    if !VALID_INVERSION_LEVELS.contains(&clean_nivel.as_str()) {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(VALID_INVERSION_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            &format!("Nivel territorial '{clean_nivel}' no válido."),
            Some(ex),
        );
    }

    let params = get_query_params(uri.query());
    let first_str = |k: &str| params.get(k).and_then(|v| v.first()).map(String::as_str);

    let estado = first_str("estado");
    let funcion = first_str("funcion");
    let tipo = first_str("tipo");
    let q = first_str("q").unwrap_or("").trim();
    let sort_by = first_str("sort");
    let order = first_str("order");

    let limit = match first_str("limit") {
        Some(s) if !s.is_empty() => match s.parse::<i64>() {
            Ok(v) if v >= 1 => v.min(500) as usize,
            Ok(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'limit' debe ser un número entero mayor a 0.",
                    None,
                )
            }
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'limit' debe ser un número entero.",
                    None,
                )
            }
        },
        _ => 50,
    };
    let offset = match first_str("offset") {
        Some(s) if !s.is_empty() => match s.parse::<i64>() {
            Ok(v) if v >= 0 => v as usize,
            Ok(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'offset' debe ser un número entero mayor o igual a 0.",
                    None,
                )
            }
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'offset' debe ser un número entero.",
                    None,
                )
            }
        },
        _ => 0,
    };

    if matches!(
        clean_nivel.as_str(),
        "nacional" | "pais" | "t2-n1" | "t2-n1_5" | "t2-n2" | "macro" | "macros" | "region"
    ) {
        if let Some(mut real) = payload_inversiones_nodo(
            &state.pool,
            &clean_nivel,
            &id_entidad,
            estado,
            tipo,
            limit,
            offset,
            Some(q),
            funcion,
            sort_by,
            order,
        )
        .await
        {
            if let Some(obj) = real.as_object_mut() {
                obj.insert(
                    "filtros".to_string(),
                    json!({
                        "estado": estado,
                        "funcion": funcion,
                        "tipo": tipo,
                        "q": q,
                    }),
                );
            }
            return json_response(&headers, &real, "application/json; charset=utf-8");
        }
    }

    let payload = json!({
        "nivel": clean_nivel,
        "id": id_entidad,
        "filtros": {
            "estado": estado,
            "funcion": funcion,
            "tipo": tipo,
            "q": q,
        },
        "total_proyectos": null,
        "total_filtrado": 0,
        "costo_actualizado_total": null,
        "presupuesto_ejecutado_total": null,
        "devengado_total": null,
        "pim_total": null,
        "beneficiarios_total": null,
        "brecha_financiera": null,
        "avance_financiero_pct": null,
        "avance_ponderado_pct": null,
        "por_tipo": {},
        "por_estado": {},
        "limit": limit,
        "offset": offset,
        "proyectos": [],
        "disponible": false,
        "mensaje": "Contrato mínimo para proyectos de inversión MEF vinculado a centros poblados y áreas de influencia preparado para integración de datos abiertos MEF / SSI. No se publican ceros cuando la fuente no está disponible.",
    });
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

pub async fn olmoearth_cuenca_territorio(
    State(state): State<AppState>,
    Path(codigo_cuenca): Path<String>,
    headers: HeaderMap,
) -> Response {
    let clean_codigo = codigo_cuenca.trim();
    if let Ok(Some(cuenca_row)) = sqlx::query(
        "SELECT id, codigo_hydrosheds, nombre FROM core_cuenca
         WHERE LOWER(codigo_hydrosheds) = LOWER($1) OR LOWER(nombre) = LOWER($1)
         LIMIT 1",
    )
    .bind(clean_codigo)
    .fetch_optional(&state.pool)
    .await
    {
        let cuenca_id: i64 = cuenca_row.try_get("id").unwrap_or(0);
        let cod_hydro: String = cuenca_row.try_get("codigo_hydrosheds").unwrap_or_default();
        let nombre_cuenca: String = cuenca_row.try_get("nombre").unwrap_or_default();

        let ccpp_rows = sqlx::query(
            "SELECT cp.id, cp.codigo_inei,
                    d.name AS distrito, p.name AS provincia, dep.name AS region
             FROM core_centropoblado cp
             LEFT JOIN core_administrativeunit d ON d.id = cp.distrito_id
             LEFT JOIN core_administrativeunit p ON p.id = cp.provincia_id
             LEFT JOIN core_administrativeunit dep ON dep.id = cp.departamento_id
             WHERE cp.cuenca_id = $1",
        )
        .bind(cuenca_id)
        .fetch_all(&state.pool)
        .await
        .unwrap_or_default();

        let mut ccpp_ids: Vec<i64> = Vec::with_capacity(ccpp_rows.len());
        let mut celdas_voronoi: Vec<String> = Vec::new();
        let mut distritos = BTreeSet::new();
        let mut provincias = BTreeSet::new();
        let mut regiones = BTreeSet::new();

        for r in ccpp_rows {
            let id: i64 = r.try_get("id").unwrap_or(0);
            let cod: String = r.try_get("codigo_inei").unwrap_or_default();
            ccpp_ids.push(id);
            if celdas_voronoi.len() < 100 && !cod.is_empty() {
                celdas_voronoi.push(cod);
            }
            if let Ok(Some(d)) = r.try_get::<Option<String>, _>("distrito") {
                distritos.insert(d);
            }
            if let Ok(Some(p)) = r.try_get::<Option<String>, _>("provincia") {
                provincias.insert(p);
            }
            if let Ok(Some(dep)) = r.try_get::<Option<String>, _>("region") {
                regiones.insert(dep);
            }
        }

        let invs: Vec<String> = if ccpp_ids.is_empty() {
            Vec::new()
        } else {
            sqlx::query_scalar::<_, String>(
                "SELECT DISTINCT ip.codigo_inversion
                 FROM core_projectcentropoblado pcp
                 JOIN core_investmentproject ip ON ip.id = pcp.project_id
                 WHERE pcp.centro_poblado_id = ANY($1)
                 LIMIT 200",
            )
            .bind(&ccpp_ids)
            .fetch_all(&state.pool)
            .await
            .unwrap_or_default()
        };

        let distritos_vec: Vec<String> = distritos.into_iter().collect();
        let provincias_vec: Vec<String> = provincias.into_iter().collect();
        let regiones_vec: Vec<String> = regiones.into_iter().collect();

        let payload = json!({
            "codigo_cuenca": cod_hydro,
            "nombre_cuenca": nombre_cuenca,
            "disponible": true,
            "total_ccpp": ccpp_ids.len(),
            "total_inversiones": invs.len(),
            "celdas_voronoi": celdas_voronoi,
            "distritos": distritos_vec,
            "provincias": provincias_vec,
            "regiones": regiones_vec,
            "departamentos": regiones_vec,
            "inversiones": invs,
        });
        return json_response(&headers, &payload, "application/json; charset=utf-8");
    }

    let payload = json!({
        "codigo_cuenca": clean_codigo,
        "nombre_cuenca": null,
        "celdas_voronoi": [],
        "distritos": [],
        "provincias": [],
        "regiones": [],
        "departamentos": [],
        "inversiones": [],
        "disponible": false,
        "mensaje": format!("Cuenca '{clean_codigo}' no encontrada en la base de datos PostGIS."),
    });
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

pub async fn olmoearth_vinculos(
    State(state): State<AppState>,
    Path((nivel, id_entidad)): Path<(String, String)>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let clean_nivel = nivel.trim().to_ascii_lowercase();
    if !VALID_INVERSION_LEVELS.contains(&clean_nivel.as_str()) {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(VALID_INVERSION_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            &format!("Nivel territorial '{clean_nivel}' no válido."),
            Some(ex),
        );
    }

    let params = get_query_params(uri.query());
    let cui_filter = params
        .get("cui")
        .and_then(|v| v.first())
        .map(|s| s.trim())
        .unwrap_or("");
    let limit = match params.get("limit").and_then(|v| v.first()) {
        Some(s) if !s.is_empty() => match s.parse::<i64>() {
            Ok(v) => v.clamp(1, 500) as usize,
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'limit' debe ser un número entero.",
                    None,
                )
            }
        },
        _ => 100,
    };
    let offset = match params.get("offset").and_then(|v| v.first()) {
        Some(s) if !s.is_empty() => match s.parse::<i64>() {
            Ok(v) => v.max(0) as usize,
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "El parámetro 'offset' debe ser un número entero.",
                    None,
                )
            }
        },
        _ => 0,
    };

    let Some((where_sql, binds)) = t2_ccpp_assignment_where(&clean_nivel, &id_entidad) else {
        let payload = json!({
            "nivel": clean_nivel,
            "id": id_entidad,
            "disponible": false,
            "ccpp_total_nodo": 0,
            "total_vinculos": 0,
            "por_nivel_evidencia": {},
            "limit": limit,
            "offset": offset,
            "vinculos": [],
        });
        return json_response(&headers, &payload, "application/json; charset=utf-8");
    };

    let count_sql = format!("SELECT COUNT(*) FROM t2_ccpp_asignacion a WHERE {where_sql}");
    let mut q_cnt = sqlx::query_scalar::<_, i64>(&count_sql);
    for b in &binds {
        q_cnt = q_cnt.bind(b);
    }
    let ccpp_total_nodo = q_cnt.fetch_one(&state.pool).await.unwrap_or(0);
    if ccpp_total_nodo == 0 {
        let payload = json!({
            "nivel": clean_nivel,
            "id": id_entidad,
            "disponible": false,
            "ccpp_total_nodo": 0,
            "total_vinculos": 0,
            "por_nivel_evidencia": {},
            "limit": limit,
            "offset": offset,
            "vinculos": [],
        });
        return json_response(&headers, &payload, "application/json; charset=utf-8");
    }

    let next_idx = binds.len() + 1;
    let v3_cui_clause = if cui_filter.is_empty() {
        String::new()
    } else {
        format!(" AND v3.cui = ${next_idx}")
    };
    let pcp_cui_clause = if cui_filter.is_empty() {
        String::new()
    } else {
        format!(" AND ip.codigo_inversion = ${next_idx}")
    };

    let sql_v3 = format!(
        "SELECT v3.cui, v3.ccpp_codigo, v3.nivel, v3.metodo, v3.jev_prob, v3.revisar
         FROM core_projectlink_v3 v3
         WHERE v3.ccpp_codigo IN (SELECT a.ccpp_id FROM t2_ccpp_asignacion a WHERE {where_sql})
         {v3_cui_clause}
         ORDER BY v3.nivel, v3.cui, v3.ccpp_codigo
         LIMIT 1000"
    );
    let sql_pcp = format!(
        "SELECT ip.codigo_inversion, cp.codigo_inei, cp.nombre, pcp.relation_type, pcp.distance_m, pcp.confidence
         FROM core_projectcentropoblado pcp
         JOIN core_investmentproject ip ON ip.id = pcp.project_id
         JOIN core_centropoblado cp ON cp.id = pcp.centro_poblado_id
         WHERE cp.codigo_inei IN (SELECT a.ccpp_id FROM t2_ccpp_asignacion a WHERE {where_sql})
         {pcp_cui_clause}
         ORDER BY ip.codigo_inversion, cp.codigo_inei
         LIMIT 1000"
    );

    let mut q_v3 = sqlx::query(&sql_v3);
    let mut q_pcp = sqlx::query(&sql_pcp);
    for b in &binds {
        q_v3 = q_v3.bind(b);
        q_pcp = q_pcp.bind(b);
    }
    if !cui_filter.is_empty() {
        q_v3 = q_v3.bind(cui_filter);
        q_pcp = q_pcp.bind(cui_filter);
    }

    let (v3_res, pcp_res) = tokio::join!(q_v3.fetch_all(&state.pool), q_pcp.fetch_all(&state.pool));
    let v3_rows = v3_res.unwrap_or_default();
    let pcp_rows = match pcp_res {
        Ok(r) => r,
        Err(e) => {
            return json_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                &format!("Error consultando vínculos en PostGIS: {e}"),
                None,
            )
        }
    };

    let mut seen_pairs: HashMap<(String, String), Map<String, Value>> = HashMap::new();
    let mut order_keys: Vec<(String, String)> = Vec::new();

    for r in v3_rows {
        let cui: String = r.try_get("cui").unwrap_or_default();
        let ccpp: String = r.try_get("ccpp_codigo").unwrap_or_default();
        let niv: String = r.try_get("nivel").unwrap_or_default();
        let metodo: String = r.try_get("metodo").unwrap_or_default();
        let jev_prob: Option<f64> = r.try_get("jev_prob").ok().flatten();
        let revisar: bool = r.try_get("revisar").unwrap_or(false);
        let pair = (cui.clone(), ccpp.clone());
        let mut obj = Map::new();
        obj.insert("cui".to_string(), json!(cui));
        obj.insert("codigo_inei".to_string(), json!(ccpp));
        obj.insert("nivel_evidencia".to_string(), json!(niv));
        obj.insert("metodo".to_string(), json!(metodo));
        obj.insert("jev_prob".to_string(), json!(jev_prob));
        obj.insert("revisar".to_string(), json!(revisar));
        obj.insert("fuente".to_string(), json!("ProjectLinkV3"));
        if !seen_pairs.contains_key(&pair) {
            order_keys.push(pair.clone());
        }
        seen_pairs.insert(pair, obj);
    }

    for r in pcp_rows {
        let cui_val: String = r.try_get("codigo_inversion").unwrap_or_default();
        let ccpp_val: String = r.try_get("codigo_inei").unwrap_or_default();
        if cui_val.is_empty() || ccpp_val.is_empty() {
            continue;
        }
        let nombre_ccpp: String = r.try_get("nombre").unwrap_or_default();
        let rel_raw: String = r.try_get("relation_type").unwrap_or_default();
        let distance_m: Option<f64> = r.try_get("distance_m").ok().flatten();
        let confidence: Option<f64> = r.try_get("confidence").ok().flatten();

        let pair = (cui_val.clone(), ccpp_val.clone());
        if let Some(existing) = seen_pairs.get_mut(&pair) {
            existing
                .entry("nombre_ccpp".to_string())
                .or_insert_with(|| json!(nombre_ccpp));
            continue;
        }
        let rel = if rel_raw.is_empty() {
            "PROXIMIDAD".to_string()
        } else {
            rel_raw
        };
        let niv = match rel.as_str() {
            "BENEFICIARIO_EXPLICITO" => "A",
            "GEOMETRIA" => "B",
            "PROXIMIDAD" => "C",
            "AREA_INFLUENCIA" => "D",
            _ => "C",
        };
        let mut obj = Map::new();
        obj.insert("cui".to_string(), json!(cui_val));
        obj.insert("codigo_inei".to_string(), json!(ccpp_val));
        obj.insert("nombre_ccpp".to_string(), json!(nombre_ccpp));
        obj.insert("nivel_evidencia".to_string(), json!(niv));
        obj.insert("metodo".to_string(), json!(rel));
        obj.insert("distance_m".to_string(), json!(distance_m));
        obj.insert("confidence".to_string(), json!(confidence));
        obj.insert("fuente".to_string(), json!("ProjectCentroPoblado"));
        order_keys.push(pair.clone());
        seen_pairs.insert(pair, obj);
    }

    let mut por_nivel: BTreeMap<String, usize> = BTreeMap::new();
    let mut all_links: Vec<Value> = Vec::with_capacity(order_keys.len());
    for pair in order_keys {
        if let Some(obj) = seen_pairs.remove(&pair) {
            if let Some(niv) = obj.get("nivel_evidencia").and_then(|v| v.as_str()) {
                *por_nivel.entry(niv.to_string()).or_insert(0) += 1;
            }
            all_links.push(Value::Object(obj));
        }
    }
    let total_vinculos = all_links.len();
    let sliced: Vec<Value> = all_links.into_iter().skip(offset).take(limit).collect();

    let payload = json!({
        "nivel": clean_nivel,
        "id": id_entidad,
        "disponible": true,
        "ccpp_total_nodo": ccpp_total_nodo,
        "total_vinculos": total_vinculos,
        "por_nivel_evidencia": por_nivel,
        "limit": limit,
        "offset": offset,
        "vinculos": sliced,
    });
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

#[derive(Clone)]
struct RainNodeSummary {
    windows: HashMap<i32, (Option<f64>, Option<f64>, String)>,
    estado: String,
    severidad: i32,
}

async fn fetch_rainfall_nodes_for_kpi(
    pool: &PgPool,
    rain_level: &str,
    node_ids: Option<&[String]>,
) -> (Option<NaiveDate>, HashMap<String, RainNodeSummary>) {
    let version = active_geometry_version(pool, rain_level).await;
    let observed = match latest_observed_date(pool, rain_level, "rainfall_acc07d", version.as_deref()).await {
        Some(d) => Some(d),
        None => latest_observed_date(pool, rain_level, "rainfall", version.as_deref()).await,
    };
    let Some(obs_date) = observed else {
        return (None, HashMap::new());
    };
    if let Some(ids) = node_ids {
        if ids.is_empty() {
            return (Some(obs_date), HashMap::new());
        }
    }

    let indices = ["rainfall", "rainfall_acc07d", "rainfall_acc15d", "rainfall_acc30d"];
    let rows = match query_rainfall_rows(
        pool,
        rain_level,
        obs_date,
        obs_date,
        &indices,
        None,
        None,
        None,
        node_ids,
        version.as_deref(),
        None,
        None,
    )
    .await
    {
        Ok((r, _)) => r,
        Err(_) => return (None, HashMap::new()),
    };

    let mut nodes: HashMap<String, RainNodeSummary> = HashMap::new();
    for r in rows {
        let win = match r.index_code.as_str() {
            "rainfall" => 1,
            "rainfall_acc07d" => 7,
            "rainfall_acc15d" => 15,
            "rainfall_acc30d" => 30,
            _ => continue,
        };
        let entry = nodes.entry(r.node_id).or_insert_with(|| RainNodeSummary {
            windows: HashMap::new(),
            estado: String::new(),
            severidad: 0,
        });
        let cls = if r.classification.is_empty() {
            "sin_dato".to_string()
        } else {
            r.classification
        };
        entry
            .windows
            .insert(win, (r.value_mm, r.anomaly_pct, cls));
    }

    for node in nodes.values_mut() {
        let classes: HashMap<i32, String> = node
            .windows
            .iter()
            .filter(|(w, _)| ALERT_WINDOWS.contains(w))
            .map(|(w, (_, _, c))| (*w, c.clone()))
            .collect();
        node.estado = if classes.is_empty() {
            "sin_dato".to_string()
        } else {
            alert_state(&classes)
        };
        node.severidad = severity_for_state(&node.estado);
    }

    (Some(obs_date), nodes)
}

fn aggregate_lluvia_summary(
    scope_node_ids: Option<&[String]>,
    rain_nodes: &HashMap<String, RainNodeSummary>,
    observed: Option<NaiveDate>,
    rain_level: &str,
) -> Value {
    let matched: Vec<&RainNodeSummary> = match scope_node_ids {
        None => rain_nodes.values().collect(),
        Some(ids) => ids.iter().filter_map(|id| rain_nodes.get(id)).collect(),
    };
    let fecha_str = observed.map(|d| d.format("%Y-%m-%d").to_string());
    if matched.is_empty() {
        return json!({
            "disponible": false,
            "nivel_fuente": rain_level,
            "fecha": fecha_str,
            "nodos_total": 0,
            "nodos_en_alerta": 0,
            "nodos_criticos": 0,
            "promedio_7d": null,
            "max_7d": null,
            "promedio_30d": null,
            "max_30d": null,
            "anomalia_pct_promedio_7d": null,
            "severidad": 0,
            "estado": "sin_dato",
            "por_estado": {},
        });
    }

    let vals_7d: Vec<f64> = matched
        .iter()
        .filter_map(|n| n.windows.get(&7).and_then(|w| w.0))
        .collect();
    let vals_30d: Vec<f64> = matched
        .iter()
        .filter_map(|n| n.windows.get(&30).and_then(|w| w.0))
        .collect();
    let anom_7d: Vec<f64> = matched
        .iter()
        .filter_map(|n| n.windows.get(&7).and_then(|w| w.1))
        .collect();

    let avg = |v: &[f64]| -> Option<f64> {
        if v.is_empty() {
            None
        } else {
            Some(round2(v.iter().sum::<f64>() / v.len() as f64))
        }
    };
    let max_v = |v: &[f64]| -> Option<f64> {
        if v.is_empty() {
            None
        } else {
            Some(round2(v.iter().copied().fold(f64::NEG_INFINITY, f64::max)))
        }
    };

    let worst = matched.iter().max_by_key(|n| n.severidad).unwrap();
    let mut por_estado: BTreeMap<String, usize> = BTreeMap::new();
    for n in &matched {
        *por_estado.entry(n.estado.clone()).or_insert(0) += 1;
    }

    json!({
        "disponible": true,
        "nivel_fuente": rain_level,
        "fecha": fecha_str,
        "nodos_total": matched.len(),
        "nodos_en_alerta": matched.iter().filter(|n| n.severidad > 0).count(),
        "nodos_criticos": matched.iter().filter(|n| n.severidad >= 2).count(),
        "promedio_7d": avg(&vals_7d),
        "max_7d": max_v(&vals_7d),
        "promedio_30d": avg(&vals_30d),
        "max_30d": max_v(&vals_30d),
        "anomalia_pct_promedio_7d": avg(&anom_7d),
        "severidad": worst.severidad,
        "estado": worst.estado,
        "por_estado": por_estado,
    })
}

fn n1_5_parent_of_n2(props: &Map<String, Value>, fallback_parent: Option<&str>) -> String {
    if let Some(p) = fallback_parent.map(str::trim).filter(|s| !s.is_empty()) {
        return p.to_string();
    }
    if let Some(p) = non_empty_prop_str(props, "n1_fragmento")
        .or_else(|| non_empty_prop_str(props, "n1_fragmento_original"))
        .or_else(|| non_empty_prop_str(props, "n1_5_id"))
        .or_else(|| non_empty_prop_str(props, "padre"))
    {
        return p.to_string();
    }
    let id_nodo = non_empty_prop_str(props, "id_nodo").unwrap_or("");
    match id_nodo.rsplit_once('.') {
        Some((head, _)) => head.to_string(),
        None => String::new(),
    }
}

fn merge_t2_nodo_props(
    mut geom_props: Map<String, Value>,
    nodo_props: Option<Value>,
    node_id: &str,
) -> Map<String, Value> {
    if let Some(np) = nodo_props.and_then(|v| v.as_object().cloned()) {
        for (k, v) in np {
            let missing_or_empty = match geom_props.get(&k) {
                None | Some(Value::Null) => true,
                Some(Value::String(s)) => s.trim().is_empty(),
                _ => false,
            };
            if missing_or_empty {
                geom_props.insert(k, v);
            }
        }
    }
    if !node_id.is_empty() && non_empty_prop_str(&geom_props, "id_nodo").is_none() {
        geom_props.insert("id_nodo".to_string(), Value::String(node_id.to_string()));
    }
    t2_properties(&geom_props)
}

async fn load_n2_props_for_parent(pool: &PgPool, n15_id: &str) -> Vec<Map<String, Value>> {
    let mut list: Vec<Map<String, Value>> = Vec::new();
    if t2_postgis_enabled() {
        if let Ok(rows) = sqlx::query(
            "SELECT DISTINCT ON (g.node_id)
                    g.node_id,
                    g.properties,
                    n.propiedades AS nodo_props
             FROM catalog_t2geometry g
             LEFT JOIN LATERAL (
                 SELECT propiedades
                 FROM t2_nodo
                 WHERE id = g.node_id AND nivel = 'n2'
                 ORDER BY version_id DESC
                 LIMIT 1
             ) n ON TRUE
             WHERE g.level = 't2-n2'
               AND g.active = TRUE
               AND (
                   g.parent_node_id = $1
                   OR g.properties->>'n1_fragmento' = $1
                   OR g.properties->>'padre' = $1
               )
             ORDER BY g.node_id, g.updated_at DESC",
        )
        .bind(n15_id)
        .fetch_all(pool)
        .await
        {
            for r in rows {
                let node_id: String = r.try_get("node_id").unwrap_or_default();
                let geom_props = r
                    .try_get::<Value, _>("properties")
                    .ok()
                    .and_then(|v| v.as_object().cloned())
                    .unwrap_or_default();
                let nodo_props = r.try_get::<Option<Value>, _>("nodo_props").ok().flatten();
                list.push(merge_t2_nodo_props(geom_props, nodo_props, &node_id));
            }
        }
        if list.is_empty() {
            if let Ok(rows) = sqlx::query(
                "SELECT DISTINCT ON (id) id, propiedades
                 FROM t2_nodo
                 WHERE nivel = 'n2' AND padre_id = $1
                 ORDER BY id, version_id DESC",
            )
            .bind(n15_id)
            .fetch_all(pool)
            .await
            {
                for r in rows {
                    let node_id: String = r.try_get("id").unwrap_or_default();
                    let nodo_props = r.try_get::<Option<Value>, _>("propiedades").ok().flatten();
                    list.push(merge_t2_nodo_props(Map::new(), nodo_props, &node_id));
                }
            }
        }
    }
    if list.is_empty() && t2_geojson_fallback_enabled() {
        let norm_parent = normalize(n15_id);
        for p in load_t2_props_list(pool, "t2-n2").await {
            let parent = n1_5_parent_of_n2(&p, None);
            if parent == n15_id || normalize(&parent) == norm_parent {
                list.push(p);
            }
        }
    }
    list
}

async fn load_n2_props_single(pool: &PgPool, n2_id: &str) -> Option<(Map<String, Value>, String)> {
    if t2_postgis_enabled() {
        if let Ok(Some(r)) = sqlx::query(
            "SELECT g.node_id,
                    g.parent_node_id,
                    g.properties,
                    n.propiedades AS nodo_props,
                    n.padre_id AS nodo_padre
             FROM catalog_t2geometry g
             LEFT JOIN LATERAL (
                 SELECT propiedades, padre_id
                 FROM t2_nodo
                 WHERE id = g.node_id AND nivel = 'n2'
                 ORDER BY version_id DESC
                 LIMIT 1
             ) n ON TRUE
             WHERE g.level = 't2-n2'
               AND g.active = TRUE
               AND (g.node_id = $1 OR LOWER(g.node_id) = LOWER($1))
             ORDER BY g.updated_at DESC
             LIMIT 1",
        )
        .bind(n2_id)
        .fetch_optional(pool)
        .await
        {
            let node_id: String = r.try_get("node_id").unwrap_or_default();
            let geom_parent: Option<String> = r.try_get("parent_node_id").ok();
            let nodo_parent: Option<String> = r.try_get("nodo_padre").ok().flatten();
            let geom_props = r
                .try_get::<Value, _>("properties")
                .ok()
                .and_then(|v| v.as_object().cloned())
                .unwrap_or_default();
            let nodo_props = r.try_get::<Option<Value>, _>("nodo_props").ok().flatten();
            let merged = merge_t2_nodo_props(geom_props, nodo_props, &node_id);
            let parent = n1_5_parent_of_n2(
                &merged,
                geom_parent
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
                    .or(nodo_parent.as_deref()),
            );
            return Some((merged, parent));
        }

        if let Ok(Some(r)) = sqlx::query(
            "SELECT id, padre_id, propiedades
             FROM t2_nodo
             WHERE nivel = 'n2' AND (id = $1 OR LOWER(id) = LOWER($1))
             ORDER BY version_id DESC
             LIMIT 1",
        )
        .bind(n2_id)
        .fetch_optional(pool)
        .await
        {
            let node_id: String = r.try_get("id").unwrap_or_default();
            let nodo_parent: Option<String> = r.try_get("padre_id").ok().flatten();
            let nodo_props = r.try_get::<Option<Value>, _>("propiedades").ok().flatten();
            let merged = merge_t2_nodo_props(Map::new(), nodo_props, &node_id);
            let parent = n1_5_parent_of_n2(&merged, nodo_parent.as_deref());
            return Some((merged, parent));
        }
    }

    if t2_geojson_fallback_enabled() {
        let norm_target = normalize(n2_id);
        for p in load_t2_props_list(pool, "t2-n2").await {
            let id_s = non_empty_prop_str(&p, "id_nodo").unwrap_or("");
            if id_s == n2_id || normalize(id_s) == norm_target {
                let parent = n1_5_parent_of_n2(&p, None);
                return Some((p, parent));
            }
        }
    }
    None
}

pub async fn olmoearth_kpis(
    State(state): State<AppState>,
    Path((nivel, id_entidad)): Path<(String, String)>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let raw_nivel = nivel.trim().to_ascii_lowercase();
    let canonical_nivel = match canonical_kpi_level(&raw_nivel) {
        Some(v) => v,
        None => {
            let mut ex = Map::new();
            ex.insert(
                "allowed_levels".to_string(),
                json!([
                    "departamento",
                    "macro",
                    "macros",
                    "n1",
                    "n1.5",
                    "n1_5",
                    "n2",
                    "nacional",
                    "pais",
                    "region",
                    "regiones",
                    "t2-macro",
                    "t2-n1",
                    "t2-n15",
                    "t2-n1_5",
                    "t2-n2",
                    "t2-region"
                ]),
            );
            return json_error(
                StatusCode::BAD_REQUEST,
                &format!("Nivel territorial '{raw_nivel}' no válido."),
                Some(ex),
            );
        }
    };

    let params = get_query_params(uri.query());
    let include_children = !matches!(
        params
            .get("include_children")
            .and_then(|v| v.first())
            .map(|s| s.trim().to_ascii_lowercase())
            .as_deref(),
        Some("false" | "0" | "no")
    );
    let include_censo = matches!(
        params
            .get("include_censo")
            .and_then(|v| v.first())
            .map(|s| s.trim().to_ascii_lowercase())
            .as_deref(),
        Some("true" | "1" | "yes" | "si")
    );
    let limit = params
        .get("limit")
        .and_then(|v| v.first())
        .and_then(|s| s.trim().parse::<usize>().ok())
        .map(|v| v.clamp(1, 5000));
    let offset = params
        .get("offset")
        .and_then(|v| v.first())
        .and_then(|s| s.trim().parse::<usize>().ok())
        .unwrap_or(0);

    let clean_id = id_entidad.trim();
    match compute_olmoearth_kpis_paged(
        &state.pool,
        canonical_nivel,
        clean_id,
        include_children,
        include_censo,
        limit,
        offset,
    )
    .await
    {
        Ok(payload) => json_response(&headers, &payload, "application/json; charset=utf-8"),
        Err(err_resp) => err_resp,
    }
}

pub async fn compute_olmoearth_kpis(
    pool: &PgPool,
    canonical_nivel: &str,
    clean_id: &str,
    include_children: bool,
    include_censo: bool,
) -> Result<Value, Response> {
    compute_olmoearth_kpis_paged(
        pool,
        canonical_nivel,
        clean_id,
        include_children,
        include_censo,
        None,
        0,
    )
    .await
}

pub async fn compute_olmoearth_kpis_paged(
    pool: &PgPool,
    canonical_nivel: &str,
    clean_id: &str,
    include_children: bool,
    include_censo: bool,
    limit: Option<usize>,
    offset: usize,
) -> Result<Value, Response> {
    let cache_key = if limit.is_none() && offset == 0 {
        format!("{canonical_nivel}|{clean_id}|{include_children}|{include_censo}")
    } else {
        format!(
            "{canonical_nivel}|{clean_id}|{include_children}|{include_censo}|{}|{offset}",
            limit.unwrap_or(0)
        )
    };
    let cache = KPIS_CACHE.get_or_init(|| RwLock::new(HashMap::new()));
    let stale_val: Option<Value> = {
        let guard = cache.read().await;
        match guard.get(&cache_key) {
            Some((ts, val)) if ts.elapsed() < StdDuration::from_secs(CACHE_TTL_SECS) => {
                return Ok(val.clone());
            }
            Some((_, val)) => Some(val.clone()),
            None => None,
        }
    };

    if let Some(val) = stale_val {
        let refreshing = KPIS_REFRESHING.get_or_init(|| std::sync::Mutex::new(HashSet::new()));
        let should_spawn = refreshing
            .lock()
            .map(|mut set| set.insert(cache_key.clone()))
            .unwrap_or(false);
        if should_spawn {
            let pool_bg = pool.clone();
            let nivel_bg = canonical_nivel.to_string();
            let id_bg = clean_id.to_string();
            let key_bg = cache_key.clone();
            if tokio::runtime::Handle::try_current().is_ok() {
                tokio::spawn(async move {
                    if let Ok(fresh) = compute_olmoearth_kpis_uncached(
                        &pool_bg,
                        &nivel_bg,
                        &id_bg,
                        include_children,
                        include_censo,
                        limit,
                        offset,
                    )
                    .await
                    {
                        let cache = KPIS_CACHE.get_or_init(|| RwLock::new(HashMap::new()));
                        let mut guard = cache.write().await;
                        guard.insert(key_bg.clone(), (Instant::now(), fresh));
                    }
                    if let Some(set) = KPIS_REFRESHING.get() {
                        if let Ok(mut guard) = set.lock() {
                            guard.remove(&key_bg);
                        }
                    }
                });
            } else if let Ok(mut set) = refreshing.lock() {
                set.remove(&cache_key);
            }
        }
        return Ok(val);
    }

    let val = compute_olmoearth_kpis_uncached(
        pool,
        canonical_nivel,
        clean_id,
        include_children,
        include_censo,
        limit,
        offset,
    )
    .await?;
    let mut guard = cache.write().await;
    guard.insert(cache_key, (Instant::now(), val.clone()));
    Ok(val)
}

async fn compute_olmoearth_kpis_uncached(
    pool: &PgPool,
    canonical_nivel: &str,
    clean_id: &str,
    include_children: bool,
    include_censo: bool,
    limit: Option<usize>,
    offset: usize,
) -> Result<Value, Response> {

    let (n1_rows, n1_5_rows) = tokio::join!(
        load_t2_props_list(pool, "t2-n1"),
        load_t2_props_list(pool, "t2-n1_5"),
    );

    let mut n1_5_by_n1: HashMap<String, Vec<usize>> = HashMap::new();
    for (idx, p15) in n1_5_rows.iter().enumerate() {
        n1_5_by_n1
            .entry(n1_parent_of_n1_5(p15))
            .or_default()
            .push(idx);
    }

    let mut breadcrumb = vec![json!({"nivel": "nacional", "id": "PERU", "nombre": "Perú"})];
    let scope_id: String;
    let scope_name: String;
    let parent_ref: Option<Value>;
    let inv_nivel: &str;
    let inv_id: String;
    let mut rain_level = "t2-n1";
    let scope_rain_ids: Option<Vec<String>>;
    let territorio_indices: Vec<usize>;
    let mut use_n1_5_for_territorio = false;
    let mut n2_single_prop: Option<Map<String, Value>> = None;
    let mut n2_child_observed: Option<NaiveDate> = None;
    let mut n2_child_rain_nodes: HashMap<String, RainNodeSummary> = HashMap::new();
    let mut total_hijos_override: Option<usize> = None;
    let mut n1_count_override: Option<usize> = None;
    let n1_5_count_override: Option<usize>;

    struct ChildSpec {
        nivel: String,
        id: String,
        nombre: String,
        props_indices: Vec<usize>,
        inline_props: Option<Map<String, Value>>,
        is_n1_5: bool,
        is_n2: bool,
        n1_count: usize,
        n1_5_count: usize,
        inv_nivel: String,
        inv_id: String,
        rain_ids: Vec<String>,
    }
    let mut child_specs: Vec<ChildSpec> = Vec::new();

    match canonical_nivel {
        "nacional" => {
            scope_id = "PERU".to_string();
            scope_name = "Nacional · Perú".to_string();
            parent_ref = None;
            inv_nivel = "nacional";
            inv_id = if clean_id.is_empty() {
                "PERU".to_string()
            } else {
                clean_id.to_string()
            };
            territorio_indices = (0..n1_rows.len()).collect();
            n1_5_count_override = Some(n1_5_rows.len());
            scope_rain_ids = None;

            if include_children {
                let mut macros_present: Vec<String> = n1_rows
                    .iter()
                    .filter_map(|p| p.get("macro").and_then(|v| v.as_str()).map(str::to_string))
                    .collect::<BTreeSet<_>>()
                    .into_iter()
                    .collect();
                if macros_present.is_empty() {
                    macros_present = VALID_MACROS.iter().map(|s| s.to_string()).collect();
                    macros_present.sort();
                }
                for macro_id in macros_present {
                    let m_indices: Vec<usize> = n1_rows
                        .iter()
                        .enumerate()
                        .filter(|(_, p)| p.get("macro").and_then(|v| v.as_str()) == Some(&macro_id))
                        .map(|(i, _)| i)
                        .collect();
                    let m_n1_ids: Vec<String> = m_indices
                        .iter()
                        .filter_map(|&i| {
                            n1_rows[i]
                                .get("id_nodo")
                                .and_then(|v| v.as_str())
                                .map(str::to_string)
                        })
                        .collect();
                    let m_n1_5_count: usize = m_n1_ids
                        .iter()
                        .map(|nid| n1_5_by_n1.get(nid).map(|v| v.len()).unwrap_or(0))
                        .sum();
                    child_specs.push(ChildSpec {
                        nivel: "macro".to_string(),
                        id: macro_id.clone(),
                        nombre: format!("Macro {}", title_case(&macro_id)),
                        props_indices: m_indices,
                        inline_props: None,
                        is_n1_5: false,
                        is_n2: false,
                        n1_count: m_n1_ids.len(),
                        n1_5_count: m_n1_5_count,
                        inv_nivel: "macro".to_string(),
                        inv_id: macro_id,
                        rain_ids: m_n1_ids,
                    });
                }
            }
        }
        "macro" => {
            let macro_id = normalize(clean_id);
            if !VALID_MACROS.contains(&macro_id.as_str()) {
                let mut ex = Map::new();
                ex.insert("allowed_macros".to_string(), json!(VALID_MACROS));
                return Err(json_error(
                    StatusCode::NOT_FOUND,
                    &format!("Macro '{clean_id}' no válida."),
                    Some(ex),
                ));
            }
            scope_id = macro_id.clone();
            scope_name = format!("Macro {}", title_case(&macro_id));
            parent_ref = Some(json!({"nivel": "nacional", "id": "PERU", "nombre": "Perú"}));
            breadcrumb.push(json!({"nivel": "macro", "id": macro_id, "nombre": scope_name}));
            inv_nivel = "macro";
            inv_id = macro_id.clone();
            territorio_indices = n1_rows
                .iter()
                .enumerate()
                .filter(|(_, p)| p.get("macro").and_then(|v| v.as_str()) == Some(&macro_id))
                .map(|(i, _)| i)
                .collect();
            let s_rain_ids: Vec<String> = territorio_indices
                .iter()
                .filter_map(|&i| {
                    n1_rows[i]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .map(str::to_string)
                })
                .collect();
            n1_5_count_override = Some(
                s_rain_ids
                    .iter()
                    .map(|nid| n1_5_by_n1.get(nid).map(|v| v.len()).unwrap_or(0))
                    .sum(),
            );
            scope_rain_ids = Some(s_rain_ids);

            if include_children {
                let mut depts: Vec<String> = territorio_indices
                    .iter()
                    .filter_map(|&i| {
                        n1_rows[i]
                            .get("departamento")
                            .and_then(|v| v.as_str())
                            .map(str::to_string)
                    })
                    .collect::<BTreeSet<_>>()
                    .into_iter()
                    .collect();
                if depts.is_empty() {
                    depts = macro_by_department()
                        .iter()
                        .filter(|(_, &m)| m == macro_id)
                        .map(|(&d, _)| d.to_string())
                        .collect::<BTreeSet<_>>()
                        .into_iter()
                        .collect();
                }
                for dept in depts {
                    let d_indices: Vec<usize> = territorio_indices
                        .iter()
                        .copied()
                        .filter(|&i| {
                            n1_rows[i].get("departamento").and_then(|v| v.as_str()) == Some(&dept)
                        })
                        .collect();
                    let d_n1_ids: Vec<String> = d_indices
                        .iter()
                        .filter_map(|&i| {
                            n1_rows[i]
                                .get("id_nodo")
                                .and_then(|v| v.as_str())
                                .map(str::to_string)
                        })
                        .collect();
                    let d_n1_5_count: usize = d_n1_ids
                        .iter()
                        .map(|nid| n1_5_by_n1.get(nid).map(|v| v.len()).unwrap_or(0))
                        .sum();
                    child_specs.push(ChildSpec {
                        nivel: "region".to_string(),
                        id: dept.clone(),
                        nombre: dept.clone(),
                        props_indices: d_indices.clone(),
                        inline_props: None,
                        is_n1_5: false,
                        is_n2: false,
                        n1_count: d_indices.len(),
                        n1_5_count: d_n1_5_count,
                        inv_nivel: "region".to_string(),
                        inv_id: dept,
                        rain_ids: d_n1_ids,
                    });
                }
            }
        }
        "region" => {
            let Some((reg_id, reg_name, dept_list, macro_name)) =
                resolve_region_scope(clean_id, &n1_rows)
            else {
                return Err(json_error(
                    StatusCode::NOT_FOUND,
                    &format!("Región '{clean_id}' no encontrada."),
                    None,
                ));
            };
            scope_id = reg_id.clone();
            scope_name = reg_name.clone();
            if let Some(ref m_name) = macro_name {
                let m_label = format!("Macro {}", title_case(m_name));
                parent_ref = Some(json!({"nivel": "macro", "id": m_name, "nombre": m_label}));
                breadcrumb.push(json!({"nivel": "macro", "id": m_name, "nombre": m_label}));
            } else {
                parent_ref = Some(json!({"nivel": "nacional", "id": "PERU", "nombre": "Perú"}));
            }
            breadcrumb.push(json!({"nivel": "region", "id": reg_id, "nombre": reg_name}));
            inv_nivel = "region";
            inv_id = reg_id;
            let dept_set: HashSet<String> = dept_list.into_iter().collect();
            territorio_indices = n1_rows
                .iter()
                .enumerate()
                .filter(|(_, p)| {
                    p.get("departamento")
                        .and_then(|v| v.as_str())
                        .map(|d| dept_set.contains(d))
                        .unwrap_or(false)
                })
                .map(|(i, _)| i)
                .collect();
            let s_rain_ids: Vec<String> = territorio_indices
                .iter()
                .filter_map(|&i| {
                    n1_rows[i]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .map(str::to_string)
                })
                .collect();
            n1_5_count_override = Some(
                s_rain_ids
                    .iter()
                    .map(|nid| n1_5_by_n1.get(nid).map(|v| v.len()).unwrap_or(0))
                    .sum(),
            );
            scope_rain_ids = Some(s_rain_ids);

            if include_children {
                let mut sorted_idx = territorio_indices.clone();
                sorted_idx.sort_by_key(|&i| {
                    n1_rows[i]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string()
                });
                for i in sorted_idx {
                    let nid = n1_rows[i]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    if nid.is_empty() {
                        continue;
                    }
                    let nom = resolve_t2_nombre(&n1_rows[i], &nid);
                    child_specs.push(ChildSpec {
                        nivel: "n1".to_string(),
                        id: nid.clone(),
                        nombre: nom,
                        props_indices: vec![i],
                        inline_props: None,
                        is_n1_5: false,
                        is_n2: false,
                        n1_count: 1,
                        n1_5_count: n1_5_by_n1.get(&nid).map(|v| v.len()).unwrap_or(0),
                        inv_nivel: "t2-n1".to_string(),
                        inv_id: nid.clone(),
                        rain_ids: vec![nid],
                    });
                }
            }
        }
        "n1" => {
            let norm_target = normalize(clean_id);
            let Some(pos) = n1_rows.iter().position(|p| {
                let id_s = p.get("id_nodo").and_then(|v| v.as_str()).unwrap_or("");
                id_s == clean_id || normalize(id_s) == norm_target
            }) else {
                return Err(json_error(
                    StatusCode::NOT_FOUND,
                    &format!("Zona N1 '{clean_id}' no encontrada."),
                    None,
                ));
            };
            let n1_prop = &n1_rows[pos];
            let canonical_n1_id = n1_prop
                .get("id_nodo")
                .and_then(|v| v.as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or(clean_id)
                .to_string();
            let dept = n1_prop.get("departamento").and_then(|v| v.as_str());
            let macro_name = n1_prop
                .get("macro")
                .and_then(|v| v.as_str())
                .or_else(|| dept.and_then(|d| macro_by_department().get(d).copied()));
            scope_id = canonical_n1_id.clone();
            scope_name = resolve_t2_nombre(n1_prop, &canonical_n1_id);
            if let Some(m_name) = macro_name {
                breadcrumb.push(json!({
                    "nivel": "macro",
                    "id": m_name,
                    "nombre": format!("Macro {}", title_case(m_name))
                }));
            }
            if let Some(d_name) = dept {
                breadcrumb.push(json!({"nivel": "region", "id": d_name, "nombre": d_name}));
                parent_ref = Some(json!({"nivel": "region", "id": d_name, "nombre": d_name}));
            } else if let Some(m_name) = macro_name {
                parent_ref = Some(json!({
                    "nivel": "macro",
                    "id": m_name,
                    "nombre": format!("Macro {}", title_case(m_name))
                }));
            } else {
                parent_ref = Some(json!({"nivel": "nacional", "id": "PERU", "nombre": "Perú"}));
            }
            breadcrumb.push(json!({"nivel": "n1", "id": canonical_n1_id, "nombre": scope_name}));

            let mut n1_5_children = n1_5_by_n1.get(&canonical_n1_id).cloned().unwrap_or_default();
            n1_5_children.sort_by_key(|&i| {
                n1_5_rows[i]
                    .get("id_nodo")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string()
            });
            inv_nivel = "t2-n1";
            inv_id = canonical_n1_id;
            territorio_indices = vec![pos];
            n1_count_override = Some(1);
            n1_5_count_override = Some(n1_5_children.len());
            rain_level = "t2-n1_5";
            let s_rain_ids: Vec<String> = n1_5_children
                .iter()
                .filter_map(|&i| {
                    n1_5_rows[i]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .map(str::to_string)
                })
                .collect();
            scope_rain_ids = Some(s_rain_ids);

            if include_children {
                for &i15 in &n1_5_children {
                    let n15_id = n1_5_rows[i15]
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string();
                    if n15_id.is_empty() {
                        continue;
                    }
                    let nom = resolve_t2_nombre(&n1_5_rows[i15], &n15_id);
                    child_specs.push(ChildSpec {
                        nivel: "n1_5".to_string(),
                        id: n15_id.clone(),
                        nombre: nom,
                        props_indices: vec![i15],
                        inline_props: None,
                        is_n1_5: true,
                        is_n2: false,
                        n1_count: 1,
                        n1_5_count: 1,
                        inv_nivel: "t2-n1_5".to_string(),
                        inv_id: n15_id.clone(),
                        rain_ids: vec![n15_id],
                    });
                }
            }
        }
        "n2" => {
            let Some((n2_prop, n15_parent_id)) = load_n2_props_single(pool, clean_id).await else {
                return Err(json_error(
                    StatusCode::NOT_FOUND,
                    &format!("Subzona N2 '{clean_id}' no encontrada."),
                    None,
                ));
            };
            let canonical_n2_id = non_empty_prop_str(&n2_prop, "id_nodo")
                .unwrap_or(clean_id)
                .to_string();
            let norm_n15 = normalize(&n15_parent_id);
            let n15_prop_opt = n1_5_rows.iter().find(|p| {
                let id_s = p.get("id_nodo").and_then(|v| v.as_str()).unwrap_or("");
                !n15_parent_id.is_empty() && (id_s == n15_parent_id || normalize(id_s) == norm_n15)
            });
            let n1_parent_id = n15_prop_opt
                .map(n1_parent_of_n1_5)
                .or_else(|| {
                    non_empty_prop_str(&n2_prop, "n1_canonico")
                        .or_else(|| non_empty_prop_str(&n2_prop, "n1_sintetico"))
                        .map(str::to_string)
                })
                .or_else(|| {
                    canonical_n2_id
                        .split_once('.')
                        .map(|(head, _)| head.to_string())
                })
                .unwrap_or_default();
            let dept = n2_prop
                .get("departamento")
                .and_then(|v| v.as_str())
                .or_else(|| {
                    n15_prop_opt.and_then(|p| p.get("departamento").and_then(|v| v.as_str()))
                })
                .or_else(|| t2_department_from_id(&canonical_n2_id));
            let macro_name = n2_prop
                .get("macro")
                .and_then(|v| v.as_str())
                .or_else(|| n15_prop_opt.and_then(|p| p.get("macro").and_then(|v| v.as_str())))
                .or_else(|| dept.and_then(|d| macro_by_department().get(d).copied()));

            scope_id = canonical_n2_id.clone();
            scope_name = resolve_t2_nombre(&n2_prop, &canonical_n2_id);
            if let Some(m_name) = macro_name {
                breadcrumb.push(json!({
                    "nivel": "macro",
                    "id": m_name,
                    "nombre": format!("Macro {}", title_case(m_name))
                }));
            }
            if let Some(d_name) = dept {
                breadcrumb.push(json!({"nivel": "region", "id": d_name, "nombre": d_name}));
            }
            if !n1_parent_id.is_empty() {
                let norm_n1 = normalize(&n1_parent_id);
                let n1_parent_name = n1_rows
                    .iter()
                    .find(|p| {
                        let id_s = p.get("id_nodo").and_then(|v| v.as_str()).unwrap_or("");
                        id_s == n1_parent_id || normalize(id_s) == norm_n1
                    })
                    .map(|p| resolve_t2_nombre(p, &n1_parent_id))
                    .unwrap_or_else(|| n1_parent_id.clone());
                breadcrumb.push(json!({"nivel": "n1", "id": n1_parent_id, "nombre": n1_parent_name}));
            }
            if !n15_parent_id.is_empty() {
                let n15_parent_name = n15_prop_opt
                    .map(|p| resolve_t2_nombre(p, &n15_parent_id))
                    .unwrap_or_else(|| n15_parent_id.clone());
                breadcrumb.push(json!({
                    "nivel": "n1_5",
                    "id": n15_parent_id,
                    "nombre": n15_parent_name
                }));
                parent_ref = Some(json!({
                    "nivel": "n1_5",
                    "id": n15_parent_id,
                    "nombre": n15_parent_name
                }));
            } else {
                parent_ref = None;
            }
            breadcrumb.push(json!({"nivel": "n2", "id": canonical_n2_id, "nombre": scope_name}));
            inv_nivel = "t2-n2";
            inv_id = canonical_n2_id.clone();
            territorio_indices = Vec::new();
            n2_single_prop = Some(n2_prop);
            n1_count_override = Some(1);
            n1_5_count_override = Some(1);
            rain_level = "t2-n2";
            scope_rain_ids = Some(vec![canonical_n2_id]);
            total_hijos_override = Some(0);
        }
        _ => {
            let norm_target = normalize(clean_id);
            let Some(pos) = n1_5_rows.iter().position(|p| {
                let id_s = p.get("id_nodo").and_then(|v| v.as_str()).unwrap_or("");
                id_s == clean_id || normalize(id_s) == norm_target
            }) else {
                return Err(json_error(
                    StatusCode::NOT_FOUND,
                    &format!("Subzona N1.5 '{clean_id}' no encontrada."),
                    None,
                ));
            };
            let n15_prop = &n1_5_rows[pos];
            let canonical_n15_id = n15_prop
                .get("id_nodo")
                .and_then(|v| v.as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or(clean_id)
                .to_string();
            let n1_parent_id = n1_parent_of_n1_5(n15_prop);
            let dept = n15_prop.get("departamento").and_then(|v| v.as_str());
            let macro_name = n15_prop
                .get("macro")
                .and_then(|v| v.as_str())
                .or_else(|| dept.and_then(|d| macro_by_department().get(d).copied()));
            scope_id = canonical_n15_id.clone();
            scope_name = resolve_t2_nombre(n15_prop, &canonical_n15_id);
            if let Some(m_name) = macro_name {
                breadcrumb.push(json!({
                    "nivel": "macro",
                    "id": m_name,
                    "nombre": format!("Macro {}", title_case(m_name))
                }));
            }
            if let Some(d_name) = dept {
                breadcrumb.push(json!({"nivel": "region", "id": d_name, "nombre": d_name}));
            }
            if !n1_parent_id.is_empty() {
                let norm_parent = normalize(&n1_parent_id);
                let n1_parent_name = n1_rows
                    .iter()
                    .find(|p| {
                        let id_s = p.get("id_nodo").and_then(|v| v.as_str()).unwrap_or("");
                        id_s == n1_parent_id || normalize(id_s) == norm_parent
                    })
                    .map(|p| resolve_t2_nombre(p, &n1_parent_id))
                    .unwrap_or_else(|| n1_parent_id.clone());
                breadcrumb.push(json!({"nivel": "n1", "id": n1_parent_id, "nombre": n1_parent_name}));
                parent_ref = Some(json!({"nivel": "n1", "id": n1_parent_id, "nombre": n1_parent_name}));
            } else {
                parent_ref = None;
            }
            breadcrumb.push(json!({"nivel": "n1_5", "id": canonical_n15_id, "nombre": scope_name}));
            inv_nivel = "t2-n1_5";
            inv_id = canonical_n15_id.clone();
            territorio_indices = vec![pos];
            use_n1_5_for_territorio = true;
            n1_count_override = Some(1);
            n1_5_count_override = Some(1);
            rain_level = "t2-n1_5";
            scope_rain_ids = Some(vec![canonical_n15_id.clone()]);

            if include_children {
                let n2_children = load_n2_props_for_parent(pool, &canonical_n15_id).await;
                total_hijos_override = Some(n2_children.len());
                if !n2_children.is_empty() {
                    let n2_ids: Vec<String> = n2_children
                        .iter()
                        .filter_map(|p| non_empty_prop_str(p, "id_nodo").map(str::to_string))
                        .collect();
                    let (obs_n2, rn_n2) =
                        fetch_rainfall_nodes_for_kpi(pool, "t2-n2", Some(&n2_ids)).await;
                    n2_child_observed = obs_n2;
                    n2_child_rain_nodes = rn_n2;

                    let mut ranked: Vec<(i32, i64, String, Map<String, Value>)> = n2_children
                        .into_iter()
                        .filter_map(|p| {
                            let id_s = non_empty_prop_str(&p, "id_nodo")?.to_string();
                            let sev = n2_child_rain_nodes
                                .get(&id_s)
                                .map(|r| r.severidad)
                                .unwrap_or(0);
                            let pob = p
                                .get("pob")
                                .or_else(|| p.get("poblacion_total"))
                                .and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64)))
                                .unwrap_or(0);
                            Some((sev, pob, id_s, p))
                        })
                        .collect();

                    ranked.sort_by(|a, b| {
                        b.0.cmp(&a.0)
                            .then_with(|| b.1.cmp(&a.1))
                            .then_with(|| a.2.cmp(&b.2))
                    });

                    let page_limit = limit.unwrap_or(100);
                    for (_, _, n2_id, n2_prop) in ranked.into_iter().skip(offset).take(page_limit) {
                        let nom = resolve_t2_nombre(&n2_prop, &n2_id);
                        child_specs.push(ChildSpec {
                            nivel: "n2".to_string(),
                            id: n2_id.clone(),
                            nombre: nom,
                            props_indices: Vec::new(),
                            inline_props: Some(n2_prop),
                            is_n1_5: false,
                            is_n2: true,
                            n1_count: 1,
                            n1_5_count: 1,
                            inv_nivel: "t2-n2".to_string(),
                            inv_id: n2_id.clone(),
                            rain_ids: vec![n2_id],
                        });
                    }
                }
            }
        }
    }

    let terr_refs: Vec<&Map<String, Value>> = if let Some(ref n2_p) = n2_single_prop {
        vec![n2_p]
    } else if use_n1_5_for_territorio {
        territorio_indices.iter().map(|&i| &n1_5_rows[i]).collect()
    } else {
        territorio_indices.iter().map(|&i| &n1_rows[i]).collect()
    };
    let territorio = aggregate_t2_territorio(
        &terr_refs,
        n1_count_override,
        n1_5_count_override,
        None,
        None,
    );
    let ccpp_total = territorio
        .get("ccpp_total")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);

    let (inv_agg, (observed, rain_nodes)) = tokio::join!(
        resolve_inversiones_agg(pool, inv_nivel, &inv_id, "", "", "", ""),
        fetch_rainfall_nodes_for_kpi(pool, rain_level, scope_rain_ids.as_deref()),
    );
    let inversiones = build_kpi_inversiones(inv_agg.as_ref(), ccpp_total);

    let lluvia = if canonical_nivel == "n1" && rain_nodes.is_empty() {
        let single_id = vec![scope_id.clone()];
        let (obs_n1, rn_n1) =
            fetch_rainfall_nodes_for_kpi(pool, "t2-n1", Some(&single_id)).await;
        aggregate_lluvia_summary(Some(&single_id), &rn_n1, obs_n1, "t2-n1")
    } else {
        aggregate_lluvia_summary(
            scope_rain_ids.as_deref(),
            &rain_nodes,
            observed,
            rain_level,
        )
    };

    let censo_fut = async {
        if include_censo {
            Some(get_brechas_censo(pool, inv_nivel, &inv_id).await)
        } else {
            None
        }
    };

    let mut child_handles = Vec::with_capacity(child_specs.len());
    for spec in &child_specs {
        let p = pool.clone();
        let c_nivel = spec.inv_nivel.clone();
        let c_id = spec.inv_id.clone();
        child_handles.push(tokio::spawn(async move {
            resolve_inversiones_agg(&p, &c_nivel, &c_id, "", "", "", "").await
        }));
    }

    let (brechas_opt, child_inv_results) = tokio::join!(censo_fut, async {
        let mut out = Vec::with_capacity(child_handles.len());
        for h in child_handles {
            out.push(h.await.ok().flatten());
        }
        out
    });

    let mut children = Vec::with_capacity(child_specs.len());
    for (spec, c_inv_agg) in child_specs.into_iter().zip(child_inv_results.into_iter()) {
        let c_refs: Vec<&Map<String, Value>> = if let Some(ref inline) = spec.inline_props {
            vec![inline]
        } else if spec.is_n1_5 {
            spec.props_indices.iter().map(|&i| &n1_5_rows[i]).collect()
        } else {
            spec.props_indices.iter().map(|&i| &n1_rows[i]).collect()
        };
        let c_terr = aggregate_t2_territorio(
            &c_refs,
            Some(spec.n1_count),
            Some(spec.n1_5_count),
            None,
            None,
        );
        let c_ccpp_tot = c_terr
            .get("ccpp_total")
            .and_then(|v| v.as_i64())
            .unwrap_or(0);
        let c_inv = build_kpi_inversiones(c_inv_agg.as_ref(), c_ccpp_tot);
        let c_lluvia = if spec.is_n2 {
            aggregate_lluvia_summary(
                Some(&spec.rain_ids),
                &n2_child_rain_nodes,
                n2_child_observed,
                "t2-n2",
            )
        } else {
            aggregate_lluvia_summary(
                Some(&spec.rain_ids),
                &rain_nodes,
                observed,
                rain_level,
            )
        };
        children.push(json!({
            "nivel": spec.nivel,
            "id": spec.id,
            "nombre": spec.nombre,
            "territorio": c_terr,
            "inversiones": c_inv,
            "lluvia": c_lluvia,
        }));
    }

    let total_hijos = total_hijos_override.unwrap_or(children.len());

    let mut payload = Map::new();
    payload.insert("nivel".to_string(), json!(canonical_nivel));
    payload.insert("id".to_string(), json!(scope_id));
    payload.insert("nombre".to_string(), json!(scope_name));
    payload.insert("parent".to_string(), parent_ref.unwrap_or(Value::Null));
    payload.insert("breadcrumb".to_string(), Value::Array(breadcrumb));
    payload.insert("territorio".to_string(), territorio);
    payload.insert("inversiones".to_string(), inversiones);
    payload.insert("lluvia".to_string(), lluvia);
    payload.insert("total_hijos".to_string(), json!(total_hijos));
    payload.insert("children".to_string(), Value::Array(children));
    payload.insert("api_version".to_string(), json!(API_VERSION));

    if let Some(brechas) = brechas_opt {
        payload.insert("brechas_censo_2017".to_string(), brechas);
    }

    let val = Value::Object(payload);
    Ok(val)
}
