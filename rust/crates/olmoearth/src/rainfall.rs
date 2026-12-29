use crate::common::{
    get_query_params, inversiones_nodo_data, json_error, json_response, round2, t2_db_nivel,
    t2_postgis_enabled, t2_unit_prefixes, AppState,
};
use crate::t2::n1_5_by_n2;
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::{DateTime, NaiveDate, Utc};
use serde_json::{json, Map, Value};
use sqlx::{PgPool, Postgres, QueryBuilder, Row};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

pub const RAIN_LEVELS: &[&str] = &[
    "t2-nacional",
    "t2-macro",
    "t2-region",
    "t2-n1",
    "t2-n1_5",
    "t2-n2",
];

pub const RAIN_INDEX_ALIASES: &[&str] = &[
    "rainfall",
    "lluvia",
    "precipitacion",
    "precipitacion_diaria_mm",
    "rainfall_daily_mm",
    "rainfall_acc07d",
    "rainfall_acc15d",
    "rainfall_acc30d",
];

pub const ALERT_WINDOWS: &[i32] = &[7, 15, 30];
pub const FORECAST_HORIZONS: &[i32] = &[1, 3, 7, 15];

pub fn canonical_rain_level(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "t2-nacional" => Some("t2-nacional"),
        "t2-macro" => Some("t2-macro"),
        "t2-region" => Some("t2-region"),
        "t2-n1" => Some("t2-n1"),
        "t2-n1_5" | "t2-n15" | "t2-n1.5" => Some("t2-n1_5"),
        "t2-n2" => Some("t2-n2"),
        _ => None,
    }
}

pub fn canonical_index_code(raw: &str) -> &str {
    match raw {
        "lluvia" | "precipitacion" | "precipitacion_diaria_mm" | "rainfall_daily_mm" => "rainfall",
        other => other,
    }
}

pub fn identify_source_family(product: &str) -> Option<&'static str> {
    let norm = product
        .trim()
        .to_uppercase()
        .replace('_', " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if norm.contains("PISCO") {
        Some("pisco")
    } else if norm.contains("CHIRPS") {
        Some("chirps")
    } else if norm.contains("CPC") {
        Some("cpc")
    } else if norm.contains("IMERG") && (norm.contains("GPM") || norm.contains("NASA")) {
        Some("imerg")
    } else if norm.contains("SENAMHI") && (norm.contains("WCS") || norm.contains("MONITOREO")) {
        Some("senamhi_wcs")
    } else {
        None
    }
}

pub fn severity_for_state(state: &str) -> i32 {
    match state {
        "lluvia_extrema" | "sequia_extrema" => 3,
        "lluvia_intensa" | "sequia_severa" => 2,
        "sequia_moderada" => 1,
        _ => 0,
    }
}

pub fn alert_state(classes_by_window: &HashMap<i32, String>) -> String {
    let cls: HashSet<&str> = classes_by_window.values().map(|s| s.as_str()).collect();
    if cls.contains("lluvia_extrema") {
        return "lluvia_extrema".to_string();
    }
    if cls.contains("lluvia_intensa") {
        return "lluvia_intensa".to_string();
    }
    for name in ["sequia_extrema", "sequia_severa", "sequia_moderada"] {
        if cls.contains(name) {
            return name.to_string();
        }
    }
    if !cls.is_empty() && cls.iter().all(|&c| c == "sin_dato") {
        return "sin_dato".to_string();
    }
    "normal".to_string()
}

pub fn normalize_node_id_variants(raw: &str, level: Option<&str>) -> Vec<String> {
    let clean = raw.trim();
    if clean.is_empty() {
        return Vec::new();
    }
    let mut variants = vec![clean.to_string()];

    // Strip known prefixes (t2-n1:, t2-n15:, t2-n1_5:, t2-n2:, dept:, dpto:, region:, macro:)
    let lower = clean.to_ascii_lowercase();
    let prefixes = [
        "t2-n1:",
        "t2-n15:",
        "t2-n1_5:",
        "t2-n2:",
        "t2-region:",
        "t2-macro:",
        "dept:",
        "dpto:",
        "region:",
        "macro:",
    ];
    let mut stripped = clean;
    for p in prefixes {
        if lower.starts_with(p) {
            stripped = clean[p.len()..].trim();
            if !stripped.is_empty() && !variants.iter().any(|v| v == stripped) {
                variants.push(stripped.to_string());
            }
            break;
        }
    }

    let is_agg_level = matches!(
        level,
        Some("t2-region" | "t2-macro" | "t2-nacional")
    ) || lower.starts_with("dept:")
        || lower.starts_with("dpto:")
        || lower.starts_with("region:")
        || lower.starts_with("macro:");

    if is_agg_level {
        let upper = stripped.to_uppercase();
        if !variants.contains(&upper) {
            variants.push(upper.clone());
        }
        for (pref, label) in t2_unit_prefixes() {
            if !pref.contains("___") && label.to_uppercase() == upper && !variants.contains(pref) {
                variants.push(pref.clone());
            }
        }
        let underscored = upper.replace(" - ", "_").replace(' ', "_").replace('-', "_");
        if !variants.contains(&underscored) {
            variants.push(underscored);
        }
        let simple_underscored = upper.replace(' ', "_");
        if !variants.contains(&simple_underscored) {
            variants.push(simple_underscored);
        }
    }
    variants
}

fn clean_ids_from_params(
    params: &HashMap<String, Vec<String>>,
    level: Option<&str>,
) -> Option<Vec<String>> {
    let mut values = Vec::new();
    if let Some(v) = params.get("id") {
        values.extend(v.iter().cloned());
    }
    if let Some(v) = params.get("node_id") {
        values.extend(v.iter().cloned());
    }
    if let Some(v) = params.get("ids") {
        for raw in v {
            for item in raw.split(',') {
                values.push(item.to_string());
            }
        }
    }
    let mut result = Vec::new();
    for val in values {
        for clean in normalize_node_id_variants(&val, level) {
            if !result.contains(&clean) {
                result.push(clean);
            }
        }
    }
    if result.is_empty() {
        None
    } else {
        Some(result)
    }
}

fn req_val<'a>(params: &'a HashMap<String, Vec<String>>, names: &[&str]) -> Option<&'a str> {
    for &name in names {
        if let Some(vals) = params.get(name) {
            if let Some(first) = vals.first() {
                let t = first.trim();
                if !t.is_empty() {
                    return Some(t);
                }
            }
        }
    }
    None
}

fn is_latest_token(raw: Option<&str>) -> bool {
    matches!(
        raw.unwrap_or("").trim().to_ascii_lowercase().as_str(),
        "latest" | "ultima" | "última" | "actual"
    )
}

fn parse_iso_date(raw: Option<&str>, param_name: &str) -> Result<Option<NaiveDate>, String> {
    let Some(s) = raw else {
        return Ok(None);
    };
    let trimmed = s.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    let prefix: String = trimmed.chars().take(10).collect();
    NaiveDate::parse_from_str(&prefix, "%Y-%m-%d")
        .map(Some)
        .map_err(|_| format!("{param_name} debe tener formato YYYY-MM-DD."))
}

pub async fn active_geometry_version(pool: &PgPool, level: &str) -> Option<String> {
    let geom_level = if matches!(level, "t2-n1" | "t2-n1_5" | "t2-n2") {
        level
    } else {
        "t2-n1"
    };
    sqlx::query_scalar::<_, String>(
        "SELECT geometry_version FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY updated_at DESC LIMIT 1",
    )
    .bind(geom_level)
    .fetch_optional(pool)
    .await
    .ok()
    .flatten()
}

pub async fn latest_observed_date(
    pool: &PgPool,
    level: &str,
    index_code: &str,
    geometry_version: Option<&str>,
) -> Option<NaiveDate> {
    let version = match geometry_version.map(str::trim).filter(|s| !s.is_empty()) {
        Some(v) => Some(v.to_string()),
        None => active_geometry_version(pool, level).await,
    };
    let canon_idx = canonical_index_code(index_code);
    if let Some(ver) = version {
        sqlx::query_scalar::<_, NaiveDate>(
            "SELECT observed_date FROM catalog_territorialrainfalldaily WHERE level = $1 AND index_code = $2 AND geometry_version = $3 ORDER BY observed_date DESC LIMIT 1",
        )
        .bind(level)
        .bind(canon_idx)
        .bind(ver)
        .fetch_optional(pool)
        .await
        .ok()
        .flatten()
    } else {
        sqlx::query_scalar::<_, NaiveDate>(
            "SELECT observed_date FROM catalog_territorialrainfalldaily WHERE level = $1 AND index_code = $2 ORDER BY observed_date DESC LIMIT 1",
        )
        .bind(level)
        .bind(canon_idx)
        .fetch_optional(pool)
        .await
        .ok()
        .flatten()
    }
}

pub async fn descendant_node_ids(
    pool: &PgPool,
    version: &str,
    ancestor_id: &str,
    level: &str,
) -> Vec<String> {
    if level == "t2-nacional" {
        return if ancestor_id == "PERU" {
            vec!["PERU".to_string()]
        } else {
            Vec::new()
        };
    }
    let Some(nivel) = t2_db_nivel(level) else {
        return Vec::new();
    };
    if ancestor_id == "PERU" {
        sqlx::query_scalar::<_, String>(
            "SELECT id FROM t2_nodo WHERE version_id = $1 AND nivel = $2 ORDER BY id",
        )
        .bind(version)
        .bind(nivel)
        .fetch_all(pool)
        .await
        .unwrap_or_default()
    } else {
        sqlx::query_scalar::<_, String>(
            "WITH RECURSIVE sub(id, nivel) AS (
                SELECT id, nivel FROM t2_nodo WHERE version_id = $1 AND id = $2
                UNION ALL
                SELECT n.id, n.nivel FROM t2_nodo n JOIN sub ON n.padre_id = sub.id
                WHERE n.version_id = $1
            )
            SELECT id FROM sub WHERE nivel = $3 ORDER BY id",
        )
        .bind(version)
        .bind(ancestor_id)
        .bind(nivel)
        .fetch_all(pool)
        .await
        .unwrap_or_default()
    }
}

#[derive(Clone, Debug)]
pub struct RainfallRow {
    pub level: String,
    pub node_id: String,
    pub parent_node_id: Option<String>,
    pub observed_date: NaiveDate,
    pub index_code: String,
    pub product: String,
    pub product_version: String,
    pub aggregation_scope: String,
    pub value_mm: Option<f64>,
    pub baseline: Option<f64>,
    pub anomaly: Option<f64>,
    pub anomaly_pct: Option<f64>,
    pub ratio: Option<f64>,
    pub percentile: Option<f64>,
    pub zscore: Option<f64>,
    pub classification: String,
    pub valid_area_pct: Option<f64>,
    pub n_cells: Option<i32>,
    pub quality: String,
    pub missing_reason: String,
    pub data_as_of: Option<DateTime<Utc>>,
    pub formula_version: String,
    pub geometry_version: String,
    pub baseline_start: Option<NaiveDate>,
    pub baseline_end: Option<NaiveDate>,
    pub baseline_window_days: Option<i16>,
    pub baseline_statistic: String,
    pub low_baseline_threshold_mm: Option<f64>,
    pub baseline_product: String,
    pub mixed_product: bool,
    pub area_km2: Option<f64>,
    pub source_asset_id: Option<i64>,
    pub updated_at: DateTime<Utc>,
    // Optional joined SourceAsset
    pub asset_source: Option<String>,
    pub asset_product: Option<String>,
    pub asset_version: Option<String>,
    pub asset_acq_date: Option<NaiveDate>,
    pub asset_storage_uri: Option<String>,
    pub asset_size_bytes: Option<i64>,
    pub asset_checksum: Option<String>,
    pub asset_license: Option<String>,
    pub asset_crs: Option<String>,
    pub asset_resolution: Option<String>,
    pub asset_status: Option<String>,
    pub asset_process_version: Option<String>,
    pub asset_metadata: Option<Value>,
}

impl RainfallRow {
    fn from_pg_row(r: &sqlx::postgres::PgRow, with_asset: bool) -> Self {
        Self {
            level: r.try_get("level").unwrap_or_default(),
            node_id: r.try_get("node_id").unwrap_or_default(),
            parent_node_id: r.try_get("parent_node_id").ok().flatten(),
            observed_date: r.try_get("observed_date").unwrap_or_default(),
            index_code: r.try_get("index_code").unwrap_or_default(),
            product: r.try_get("product").unwrap_or_default(),
            product_version: r.try_get("product_version").unwrap_or_default(),
            aggregation_scope: r.try_get("aggregation_scope").unwrap_or_default(),
            value_mm: r.try_get("value_mm").ok().flatten(),
            baseline: r.try_get("baseline").ok().flatten(),
            anomaly: r.try_get("anomaly").ok().flatten(),
            anomaly_pct: r.try_get("anomaly_pct").ok().flatten(),
            ratio: r.try_get("ratio").ok().flatten(),
            percentile: r.try_get("percentile").ok().flatten(),
            zscore: r.try_get("zscore").ok().flatten(),
            classification: r.try_get("classification").unwrap_or_default(),
            valid_area_pct: r.try_get("valid_area_pct").ok().flatten(),
            n_cells: r.try_get("n_cells").ok().flatten(),
            quality: r.try_get("quality").unwrap_or_default(),
            missing_reason: r.try_get("missing_reason").unwrap_or_default(),
            data_as_of: r.try_get("data_as_of").ok().flatten(),
            formula_version: r.try_get("formula_version").unwrap_or_default(),
            geometry_version: r.try_get("geometry_version").unwrap_or_default(),
            baseline_start: r.try_get("baseline_start").ok().flatten(),
            baseline_end: r.try_get("baseline_end").ok().flatten(),
            baseline_window_days: r.try_get("baseline_window_days").ok().flatten(),
            baseline_statistic: r.try_get("baseline_statistic").unwrap_or_default(),
            low_baseline_threshold_mm: r.try_get("low_baseline_threshold_mm").ok().flatten(),
            baseline_product: r.try_get("baseline_product").unwrap_or_default(),
            mixed_product: r.try_get("mixed_product").unwrap_or(false),
            area_km2: r.try_get("area_km2").ok().flatten(),
            source_asset_id: r.try_get("source_asset_id").ok().flatten(),
            updated_at: r.try_get("updated_at").unwrap_or_else(|_| Utc::now()),
            asset_source: if with_asset { r.try_get("asset_source").ok().flatten() } else { None },
            asset_product: if with_asset { r.try_get("asset_product").ok().flatten() } else { None },
            asset_version: if with_asset { r.try_get("asset_version").ok().flatten() } else { None },
            asset_acq_date: if with_asset { r.try_get("asset_acq_date").ok().flatten() } else { None },
            asset_storage_uri: if with_asset { r.try_get("asset_storage_uri").ok().flatten() } else { None },
            asset_size_bytes: if with_asset { r.try_get("asset_size_bytes").ok().flatten() } else { None },
            asset_checksum: if with_asset { r.try_get("asset_checksum").ok().flatten() } else { None },
            asset_license: if with_asset { r.try_get("asset_license").ok().flatten() } else { None },
            asset_crs: if with_asset { r.try_get("asset_crs").ok().flatten() } else { None },
            asset_resolution: if with_asset { r.try_get("asset_resolution").ok().flatten() } else { None },
            asset_status: if with_asset { r.try_get("asset_status").ok().flatten() } else { None },
            asset_process_version: if with_asset { r.try_get("asset_process_version").ok().flatten() } else { None },
            asset_metadata: if with_asset { r.try_get("asset_metadata").ok().flatten() } else { None },
        }
    }

    pub fn to_payload(&self) -> Value {
        let source_asset = if let Some(aid) = self.source_asset_id {
            json!({
                "id": aid,
                "source": self.asset_source,
                "product": self.asset_product,
                "version": self.asset_version,
                "acquisition_date": self.asset_acq_date.map(|d| d.format("%Y-%m-%d").to_string()),
                "storage_uri": self.asset_storage_uri,
                "size_bytes": self.asset_size_bytes,
                "checksum": self.asset_checksum,
                "license": self.asset_license,
                "crs": self.asset_crs,
                "resolution": self.asset_resolution,
                "status": self.asset_status,
                "process_version": self.asset_process_version,
                "metadata": self.asset_metadata,
            })
        } else {
            Value::Null
        };

        let source_family = identify_source_family(&self.product);
        let opt_str = |s: &str| -> Value {
            if s.is_empty() {
                Value::Null
            } else {
                Value::String(s.to_string())
            }
        };

        json!({
            "level": self.level,
            "node_id": self.node_id,
            "parent_node_id": self.parent_node_id,
            "observed_date": self.observed_date.format("%Y-%m-%d").to_string(),
            "index": self.index_code,
            "indice": self.index_code,
            "product": self.product,
            "product_version": self.product_version,
            "source_family": source_family,
            "baseline_product": opt_str(&self.baseline_product),
            "mixed_product": self.mixed_product,
            "comparability_status": if self.mixed_product { "mixed_product_no_calibration" } else { "same_product_or_legacy" },
            "aggregation_scope": self.aggregation_scope,
            "unit": "mm/día",
            "value_mm": self.value_mm,
            "baseline": self.baseline,
            "baseline_mm": self.baseline,
            "anomaly": self.anomaly,
            "anomaly_mm": self.anomaly,
            "anomaly_pct": self.anomaly_pct,
            "variation_pct": self.anomaly_pct,
            "ratio": self.ratio,
            "percentile": self.percentile,
            "zscore": self.zscore,
            "classification": opt_str(&self.classification),
            "valid_area_pct": self.valid_area_pct,
            "n_cells": self.n_cells,
            "quality": opt_str(&self.quality),
            "missing_reason": opt_str(&self.missing_reason),
            "data_as_of": self.data_as_of.map(|d| d.to_rfc3339()),
            "formula_version": self.formula_version,
            "geometry_version": self.geometry_version,
            "area_km2": self.area_km2,
            "source_asset_id": self.source_asset_id,
            "source_asset": source_asset,
            "baseline_start": self.baseline_start.map(|d| d.format("%Y-%m-%d").to_string()),
            "baseline_end": self.baseline_end.map(|d| d.format("%Y-%m-%d").to_string()),
            "baseline_window_days": self.baseline_window_days,
            "baseline_statistic": opt_str(&self.baseline_statistic),
            "low_baseline_threshold_mm": self.low_baseline_threshold_mm,
        })
    }
}

pub fn dedupe_rainfall_rows(rows: Vec<RainfallRow>) -> Vec<RainfallRow> {
    let mut best: HashMap<(String, NaiveDate, String), RainfallRow> = HashMap::new();
    for row in rows {
        let key = (
            row.node_id.clone(),
            row.observed_date,
            row.index_code.clone(),
        );
        let replace = match best.get(&key) {
            None => true,
            Some(prev) => {
                let r_new = (
                    row.mixed_product,
                    -row.updated_at.timestamp_micros(),
                    &row.product,
                    &row.product_version,
                );
                let r_prev = (
                    prev.mixed_product,
                    -prev.updated_at.timestamp_micros(),
                    &prev.product,
                    &prev.product_version,
                );
                r_new < r_prev
            }
        };
        if replace {
            best.insert(key, row);
        }
    }
    let mut out: Vec<RainfallRow> = best.into_values().collect();
    out.sort_by(|a, b| {
        a.observed_date
            .cmp(&b.observed_date)
            .then_with(|| a.node_id.cmp(&b.node_id))
    });
    out
}

#[allow(clippy::too_many_arguments)]
pub async fn query_rainfall_rows(
    pool: &PgPool,
    level: &str,
    date_from: NaiveDate,
    date_to: NaiveDate,
    index_codes: &[&str],
    product: Option<&str>,
    product_version: Option<&str>,
    aggregation_scope: Option<&str>,
    node_ids: Option<&[String]>,
    geometry_version: Option<&str>,
    parent_node_id: Option<&str>,
    ancestor_node_id: Option<&str>,
) -> Result<(Vec<RainfallRow>, Option<String>), String> {
    let mut note = None;
    let resolved_ver = match geometry_version.map(str::trim).filter(|s| !s.is_empty()) {
        Some(v) => Some(v.to_string()),
        None => active_geometry_version(pool, level).await,
    };

    let used_ver = match resolved_ver {
        Some(v) => Some(v),
        None => {
            let latest = sqlx::query_scalar::<_, String>(
                "SELECT geometry_version FROM catalog_territorialrainfalldaily
                 WHERE level = $1 AND observed_date BETWEEN $2 AND $3 AND index_code = ANY($4)
                 ORDER BY updated_at DESC LIMIT 1",
            )
            .bind(level)
            .bind(date_from)
            .bind(date_to)
            .bind(index_codes)
            .fetch_optional(pool)
            .await
            .ok()
            .flatten();
            if let Some(ref l) = latest {
                note = Some(format!(
                    "Sin T2Geometry activa; se usó la geometry_version más reciente ({l})."
                ));
            }
            latest
        }
    };

    let mut clean_ids: Vec<String> = node_ids
        .map(|s| {
            s.iter()
                .map(|x| x.trim().to_string())
                .filter(|x| !x.is_empty())
                .collect()
        })
        .unwrap_or_default();

    if let Some(anc) = ancestor_node_id {
        let descendants = match used_ver {
            Some(ref v) => descendant_node_ids(pool, v, anc, level).await,
            None => Vec::new(),
        };
        if clean_ids.is_empty() {
            clean_ids = descendants;
        } else {
            let desc_set: HashSet<String> = descendants.into_iter().collect();
            clean_ids.retain(|id| desc_set.contains(id));
        }
        if clean_ids.is_empty() {
            return Ok((Vec::new(), note));
        }
    }

    let mut qb: QueryBuilder<Postgres> = QueryBuilder::new(
        "SELECT d.level, d.node_id, d.parent_node_id, d.observed_date, d.index_code,
                d.product, d.product_version, d.aggregation_scope,
                d.value_mm, d.baseline, d.anomaly, d.anomaly_pct, d.ratio,
                d.percentile, d.zscore, d.classification, d.valid_area_pct,
                d.n_cells, d.quality, d.missing_reason, d.data_as_of,
                d.formula_version, d.geometry_version,
                d.baseline_start, d.baseline_end, d.baseline_window_days,
                d.baseline_statistic, d.low_baseline_threshold_mm,
                d.baseline_product, d.mixed_product, d.area_km2,
                d.source_asset_id, d.updated_at,
                sa.source AS asset_source, sa.product AS asset_product,
                sa.version AS asset_version, sa.acquisition_date AS asset_acq_date,
                sa.storage_uri AS asset_storage_uri, sa.size_bytes AS asset_size_bytes,
                sa.checksum AS asset_checksum, sa.license AS asset_license,
                sa.crs AS asset_crs, sa.resolution AS asset_resolution,
                sa.status AS asset_status, sa.process_version AS asset_process_version,
                sa.metadata AS asset_metadata
         FROM catalog_territorialrainfalldaily d
         LEFT JOIN catalog_sourceasset sa ON sa.id = d.source_asset_id
         WHERE d.level = ",
    );
    qb.push_bind(level);
    qb.push(" AND d.observed_date BETWEEN ")
        .push_bind(date_from)
        .push(" AND ")
        .push_bind(date_to);
    qb.push(" AND d.index_code = ANY(").push_bind(index_codes).push(")");

    if let Some(ref v) = used_ver {
        qb.push(" AND d.geometry_version = ").push_bind(v);
    }
    if let Some(p) = product {
        qb.push(" AND d.product = ").push_bind(p);
    }
    if let Some(pv) = product_version {
        qb.push(" AND d.product_version = ").push_bind(pv);
    }
    if let Some(ag) = aggregation_scope {
        qb.push(" AND d.aggregation_scope = ").push_bind(ag);
    }
    if let Some(pid) = parent_node_id {
        qb.push(" AND d.parent_node_id = ").push_bind(pid);
    }
    if !clean_ids.is_empty() {
        qb.push(" AND d.node_id = ANY(").push_bind(clean_ids).push(")");
    }
    qb.push(" ORDER BY d.observed_date ASC, d.node_id ASC");

    let rows = qb
        .build()
        .fetch_all(pool)
        .await
        .map_err(|e| format!("No se pudo consultar TerritorialRainfallDaily: {e}"))?;

    let parsed: Vec<RainfallRow> = rows
        .iter()
        .map(|r| RainfallRow::from_pg_row(r, true))
        .collect();
    Ok((dedupe_rainfall_rows(parsed), note))
}

pub async fn node_population(pool: &PgPool, version: &str, level: &str) -> HashMap<String, i64> {
    let Some(query_level) = (if level == "t2-nacional" {
        Some("macro")
    } else {
        t2_db_nivel(level)
    }) else {
        return HashMap::new();
    };
    let rows = sqlx::query(
        "SELECT id, (propiedades->>'pob')::float8 AS pob FROM t2_nodo WHERE version_id = $1 AND nivel = $2",
    )
    .bind(version)
    .bind(query_level)
    .fetch_all(pool)
    .await
    .unwrap_or_default();

    let mut map = HashMap::new();
    for r in rows {
        let id: String = r.try_get("id").unwrap_or_default();
        let pob: Option<f64> = r.try_get("pob").ok().flatten();
        if let Some(p) = pob {
            map.insert(id, p as i64);
        }
    }
    if level == "t2-nacional" {
        if map.is_empty() {
            return HashMap::new();
        }
        let sum: i64 = map.values().sum();
        let mut nat = HashMap::new();
        nat.insert("PERU".to_string(), sum);
        return nat;
    }
    map
}

async fn cached_level_investments(
    state: &AppState,
    level: &str,
) -> HashMap<String, Value> {
    if let Ok(guard) = state.caches.level_investments.read() {
        if let Some(cached) = guard.get(level) {
            return cached.clone();
        }
    }

    let mut cuis_by_node: HashMap<String, HashMap<String, (f64, f64, f64)>> = HashMap::new();

    if let Some(data) = inversiones_nodo_data() {
        let por_nodo = data.get("por_nodo").and_then(|v| v.as_object());
        let proyectos = data.get("proyectos").and_then(|v| v.as_object());
        let jerarquia = data.get("jerarquia").and_then(|v| v.as_object());

        let inv_tuple = |cui: &str| -> (f64, f64, f64) {
            let p = proyectos.and_then(|m| m.get(cui)).and_then(|v| v.as_object());
            let f = |k: &str| {
                p.and_then(|o| o.get(k))
                    .and_then(|v| v.as_f64())
                    .unwrap_or(0.0)
            };
            (
                f("costo_actualizado"),
                f("presupuesto_ejecutado"),
                f("presupuesto_planificado"),
            )
        };

        let add_entries =
            |bucket: &mut HashMap<String, (f64, f64, f64)>, entries: Option<&Vec<Value>>| {
                if let Some(arr) = entries {
                    for entry in arr {
                        if let Some(cui) = entry
                            .as_array()
                            .and_then(|a| a.first())
                            .and_then(|v| v.as_str())
                        {
                            if !cui.is_empty() && !bucket.contains_key(cui) {
                                bucket.insert(cui.to_string(), inv_tuple(cui));
                            }
                        }
                    }
                }
            };

        if let Some(pn) = por_nodo {
            match level {
                "t2-n1" | "t2-n2" => {
                    for (nid, entries_val) in pn {
                        if let Some(arr) = entries_val.as_array() {
                            if !arr.is_empty() {
                                add_entries(cuis_by_node.entry(nid.clone()).or_default(), Some(arr));
                            }
                        }
                    }
                }
                "t2-n1_5" => {
                    for (n2_id, n1_5_id) in n1_5_by_n2(&state.pool).await {
                        add_entries(
                            cuis_by_node.entry(n1_5_id).or_default(),
                            pn.get(&n2_id).and_then(|v| v.as_array()),
                        );
                    }
                }
                "t2-region" => {
                    if let Some(jer) = jerarquia {
                        for regiones in jer.values() {
                            if let Some(rmap) = regiones.as_object() {
                                for (region_id, n1_ids) in rmap {
                                    let bucket = cuis_by_node.entry(region_id.clone()).or_default();
                                    if let Some(arr) = n1_ids.as_array() {
                                        for n1 in arr {
                                            if let Some(s) = n1.as_str() {
                                                add_entries(
                                                    bucket,
                                                    pn.get(s).and_then(|v| v.as_array()),
                                                );
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                "t2-macro" => {
                    if let Some(jer) = jerarquia {
                        for (macro_id, regiones) in jer {
                            let bucket = cuis_by_node.entry(macro_id.clone()).or_default();
                            if let Some(rmap) = regiones.as_object() {
                                for n1_ids in rmap.values() {
                                    if let Some(arr) = n1_ids.as_array() {
                                        for n1 in arr {
                                            if let Some(s) = n1.as_str() {
                                                add_entries(
                                                    bucket,
                                                    pn.get(s).and_then(|v| v.as_array()),
                                                );
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                "t2-nacional" => {
                    if let Some(jer) = jerarquia {
                        let bucket = cuis_by_node.entry("PERU".to_string()).or_default();
                        for regiones in jer.values() {
                            if let Some(rmap) = regiones.as_object() {
                                for n1_ids in rmap.values() {
                                    if let Some(arr) = n1_ids.as_array() {
                                        for n1 in arr {
                                            if let Some(s) = n1.as_str() {
                                                add_entries(
                                                    bucket,
                                                    pn.get(s).and_then(|v| v.as_array()),
                                                );
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                _ => {}
            }
        }
    }

    let col = match level {
        "t2-n1" => Some("n1_id"),
        "t2-n1_5" => Some("n1_5_id"),
        "t2-n2" => Some("n2_id"),
        _ => None,
    };
    if let (Some(c_name), true) = (col, t2_postgis_enabled()) {
        let sql = format!(
            "SELECT DISTINCT a.{c_name}, ip.codigo_inversion,
                    COALESCE(ip.costo_actualizado, 0)::float8,
                    COALESCE(ip.presupuesto_ejecutado, 0)::float8,
                    COALESCE(ip.presupuesto_planificado, 0)::float8
             FROM t2_ccpp_asignacion a
             JOIN core_centropoblado cp ON cp.codigo_inei = a.ccpp_id
             JOIN core_projectcentropoblado pcp ON pcp.centro_poblado_id = cp.id
             JOIN core_investmentproject ip ON ip.id = pcp.project_id
             WHERE a.{c_name} IS NOT NULL AND a.{c_name} <> ''
               AND ip.codigo_inversion IS NOT NULL AND ip.codigo_inversion <> ''"
        );
        if let Ok(rows) = sqlx::query(&sql).fetch_all(&state.pool).await {
            for r in rows {
                let nid: String = r.try_get(0).unwrap_or_default();
                let cui: String = r.try_get(1).unwrap_or_default();
                let c_val: f64 = r.try_get(2).unwrap_or(0.0);
                let d_val: f64 = r.try_get(3).unwrap_or(0.0);
                let p_val: f64 = r.try_get(4).unwrap_or(0.0);
                let bucket = cuis_by_node.entry(nid).or_default();
                match bucket.get_mut(&cui) {
                    None => {
                        bucket.insert(cui, (c_val, d_val, p_val));
                    }
                    Some(prev) => {
                        if c_val != 0.0 && prev.0 == 0.0 {
                            *prev = (c_val, d_val, p_val);
                        } else {
                            if prev.0 == 0.0 {
                                prev.0 = c_val;
                            }
                            if prev.1 == 0.0 {
                                prev.1 = d_val;
                            }
                            if prev.2 == 0.0 {
                                prev.2 = p_val;
                            }
                        }
                    }
                }
            }
        }
    }

    let mut result = HashMap::with_capacity(cuis_by_node.len());
    for (nid, cuis) in cuis_by_node {
        let costo_tot = round2(cuis.values().map(|v| v.0).sum());
        let dev_tot = round2(cuis.values().map(|v| v.1).sum());
        let pim_tot = round2(cuis.values().map(|v| v.2).sum());
        let brecha = round2(costo_tot - dev_tot);
        let avance = if costo_tot > 0.0 {
            Some(round2((dev_tot / costo_tot) * 100.0))
        } else {
            None
        };
        result.insert(
            nid,
            json!({
                "n_proyectos": cuis.len(),
                "costo_actualizado": costo_tot,
                "devengado": dev_tot,
                "pim": pim_tot,
                "brecha_financiera": brecha,
                "avance_costo_pct": avance,
                "avance_financiero_pct": avance,
            }),
        );
    }

    if let Ok(mut guard) = state.caches.level_investments.write() {
        guard.insert(level.to_string(), result.clone());
    }
    result
}

pub async fn rainfall_batch(
    State(state): State<AppState>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let params = get_query_params(uri.query());
    let raw_level = req_val(&params, &["nivel", "level"]).unwrap_or("");
    if raw_level.is_empty() {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(RAIN_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            "El parámetro nivel es obligatorio.",
            Some(ex),
        );
    }
    let Some(level) = canonical_rain_level(raw_level) else {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(RAIN_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            &format!("Nivel territorial '{raw_level}' no válido."),
            Some(ex),
        );
    };

    let window = req_val(&params, &["ventana", "window"])
        .unwrap_or("daily")
        .to_ascii_lowercase();
    if window != "daily" && window != "diaria" {
        return json_error(
            StatusCode::BAD_REQUEST,
            "La ventana de lluvia debe ser daily/diaria.",
            None,
        );
    }

    let index_code = req_val(&params, &["indice", "index", "metric"])
        .unwrap_or("rainfall")
        .to_ascii_lowercase();
    if !RAIN_INDEX_ALIASES.contains(&index_code.as_str()) {
        let mut ex = Map::new();
        ex.insert("allowed_indices".to_string(), json!(RAIN_INDEX_ALIASES));
        return json_error(
            StatusCode::BAD_REQUEST,
            "Índice de lluvia no válido.",
            Some(ex),
        );
    }

    let raw_date = req_val(&params, &["fecha", "date"]);
    let mut raw_from = req_val(&params, &["desde", "date_from"]).or(raw_date).map(str::to_string);
    let mut raw_to = req_val(&params, &["hasta", "date_to"]).or(raw_date).map(str::to_string);
    let geometry_version = req_val(&params, &["geometry_version", "version_geometria"]);

    if is_latest_token(raw_from.as_deref()) || is_latest_token(raw_to.as_deref()) {
        let latest = latest_observed_date(&state.pool, level, &index_code, geometry_version).await;
        let iso = latest.map(|d| d.format("%Y-%m-%d").to_string());
        raw_from = iso.clone();
        raw_to = iso;
    }

    let date_from = match parse_iso_date(raw_from.as_deref(), "fecha/desde") {
        Ok(Some(d)) => d,
        Ok(None) => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "Se requiere fecha o el par desde/hasta (o fecha=latest con filas publicadas).",
                None,
            )
        }
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let date_to = match parse_iso_date(raw_to.as_deref(), "fecha/hasta") {
        Ok(Some(d)) => d,
        Ok(None) => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "Se requiere fecha o el par desde/hasta (o fecha=latest con filas publicadas).",
                None,
            )
        }
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    if date_from > date_to {
        return json_error(
            StatusCode::BAD_REQUEST,
            "desde no puede ser posterior a hasta.",
            None,
        );
    }

    let product = req_val(&params, &["producto", "product"]);
    let product_version = req_val(&params, &["version", "product_version"]);
    let aggregation_scope = req_val(&params, &["agregacion", "aggregation_scope"]);
    let node_ids = clean_ids_from_params(&params, Some(level));
    let parent_node_id = req_val(&params, &["padre", "parent"]);
    let ancestor_node_id = req_val(&params, &["ancestro", "ancestor"]);
    let canon_idx = canonical_index_code(&index_code);

    let (rows, unavailable_reason) = match query_rainfall_rows(
        &state.pool,
        level,
        date_from,
        date_to,
        &[canon_idx],
        product,
        product_version,
        aggregation_scope,
        node_ids.as_deref(),
        geometry_version,
        parent_node_id,
        ancestor_node_id,
    )
    .await
    {
        Ok((r, note)) => (r, note),
        Err(reason) => (Vec::new(), Some(reason)),
    };

    let series: Vec<Value> = rows.iter().map(|r| r.to_payload()).collect();
    let mixed_product = series
        .iter()
        .any(|item| item.get("mixed_product").and_then(|v| v.as_bool()).unwrap_or(false));
    let comparable_rows: Vec<&Value> = series
        .iter()
        .filter(|item| {
            item.get("baseline_product").map(|v| !v.is_null()).unwrap_or(false)
                && item.get("product").map(|v| !v.is_null()).unwrap_or(false)
        })
        .collect();
    let same_product: Option<bool> = if mixed_product {
        Some(false)
    } else if !series.is_empty()
        && comparable_rows.len() == series.len()
        && comparable_rows
            .iter()
            .all(|item| item.get("baseline_product") == item.get("product"))
    {
        Some(true)
    } else {
        None
    };
    let comparability_status = if mixed_product {
        "mixed_product_no_calibration"
    } else if same_product == Some(true) {
        "same_product"
    } else {
        "legacy_or_undeclared"
    };
    let source_families: Vec<String> = series
        .iter()
        .filter_map(|item| item.get("source_family").and_then(|v| v.as_str()).map(str::to_string))
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();

    let single_val = |key: &str| -> Value {
        let mut vals = BTreeSet::new();
        let mut last = Value::Null;
        for item in &series {
            if let Some(v) = item.get(key) {
                if !v.is_null() {
                    vals.insert(v.to_string());
                    last = v.clone();
                }
            }
        }
        if vals.len() == 1 {
            last
        } else {
            Value::Null
        }
    };

    let baseline_contract = json!({
        "same_product": if series.is_empty() { Value::Null } else { json!(same_product) },
        "source_families": source_families,
        "mixed_product": mixed_product,
        "comparability_status": comparability_status,
        "window_days_each_side": single_val("baseline_window_days"),
        "statistic": single_val("baseline_statistic"),
        "low_baseline_threshold_mm": single_val("low_baseline_threshold_mm"),
        "start": single_val("baseline_start"),
        "end": single_val("baseline_end"),
        "zeros_included": true,
        "leap_day_rule": "Feb 29 se asigna a Feb 28",
        "relative_formula": "100 * (value_mm - baseline) / baseline; NULL si baseline <= umbral",
        "declared_by_rows": !series.is_empty(),
    });

    let available = !series.is_empty();
    let mut message = if available {
        "Resultados diarios publicados desde TerritorialRainfallDaily.".to_string()
    } else {
        "No hay filas diarias publicadas para los filtros solicitados; no se inventaron datos de lluvia.".to_string()
    };
    if let Some(reason) = unavailable_reason {
        message = format!("{message} {reason}");
    }

    let payload = json!({
        "type": "TerritorialRainfallDailyBatch",
        "available": available,
        "disponible": available,
        "status": if available { "available" } else { "unavailable" },
        "level": level,
        "indice": index_code,
        "index": index_code,
        "ventana": "daily",
        "producto": product,
        "product_version": product_version,
        "agregacion": aggregation_scope,
        "periodo": {
            "desde": date_from.format("%Y-%m-%d").to_string(),
            "hasta": date_to.format("%Y-%m-%d").to_string(),
        },
        "variable": "precipitacion_diaria",
        "unit": "mm/día",
        "kpi_principal": "anomaly_pct",
        "kpi_label": "Variación vs histórico",
        "kpi_unit": "%",
        "source_families": source_families,
        "mixed_product": mixed_product,
        "baseline_contract": baseline_contract,
        "node_ids": node_ids,
        "n_registros": series.len(),
        "series": series,
        "mensaje": message,
    });
    json_response(&headers, &payload, "application/json; charset=utf-8")
}

fn matches_state(state: &str, wanted: &str) -> bool {
    let w = wanted.to_ascii_lowercase();
    match w.as_str() {
        "alerta" => severity_for_state(state) > 0,
        "lluvia" => state.starts_with("lluvia"),
        "sequia" => state.starts_with("sequia"),
        _ => state == w,
    }
}

pub async fn forecast_summary_metadata(
    pool: &PgPool,
    level: &str,
    geometry_version: Option<&str>,
) -> Map<String, Value> {
    let mut map = Map::new();
    let res = if let Some(ver) = geometry_version {
        sqlx::query(
            "SELECT issue_date, model_name FROM catalog_territorialrainfallforecast
             WHERE level = $1 AND geometry_version = $2
             ORDER BY issue_date DESC, updated_at DESC LIMIT 1",
        )
        .bind(level)
        .bind(ver)
        .fetch_optional(pool)
        .await
    } else {
        sqlx::query(
            "SELECT issue_date, model_name FROM catalog_territorialrainfallforecast
             WHERE level = $1
             ORDER BY issue_date DESC, updated_at DESC LIMIT 1",
        )
        .bind(level)
        .fetch_optional(pool)
        .await
    };
    if let Ok(Some(row)) = res {
        let issue_date: NaiveDate = row.try_get("issue_date").unwrap_or_default();
        let model_name: String = row.try_get("model_name").unwrap_or_default();
        map.insert("forecast_available".to_string(), json!(true));
        map.insert(
            "forecast_issue_date".to_string(),
            json!(issue_date.format("%Y-%m-%d").to_string()),
        );
        map.insert("forecast_model".to_string(), json!(model_name));
    } else {
        map.insert("forecast_available".to_string(), json!(false));
    }
    map
}

pub async fn rainfall_monitor(
    State(state): State<AppState>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let params = get_query_params(uri.query());
    let raw_level = req_val(&params, &["nivel", "level"]).unwrap_or("");
    let Some(level) = canonical_rain_level(raw_level) else {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(RAIN_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            "Nivel territorial no válido.",
            Some(ex),
        );
    };

    let requested_version = req_val(&params, &["geometry_version", "version_geometria"]);
    let resolved_version = match requested_version {
        Some(v) => Some(v.to_string()),
        None => active_geometry_version(&state.pool, level).await,
    };

    let mut raw_date = req_val(&params, &["fecha", "date"]).map(str::to_string);
    if is_latest_token(raw_date.as_deref()) {
        let latest = latest_observed_date(
            &state.pool,
            level,
            "rainfall_acc30d",
            resolved_version.as_deref(),
        )
        .await;
        raw_date = latest.map(|d| d.format("%Y-%m-%d").to_string());
    }
    let observed = match parse_iso_date(raw_date.as_deref(), "fecha") {
        Ok(Some(d)) => d,
        Ok(None) => {
            return json_error(
                StatusCode::BAD_REQUEST,
                "fecha es obligatoria (YYYY-MM-DD) o latest con filas publicadas.",
                None,
            )
        }
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };

    let limit = match req_val(&params, &["limite", "limit"]) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) => v.clamp(1, 5000) as usize,
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "limite debe ser un entero.",
                    None,
                )
            }
        },
        None => 200,
    };

    let product = req_val(&params, &["producto", "product"]);
    let product_version = req_val(&params, &["version", "product_version"]);
    let aggregation_scope = req_val(&params, &["agregacion", "aggregation_scope"]);
    let node_ids = clean_ids_from_params(&params, Some(level));
    let parent_node_id = req_val(&params, &["padre", "parent"]);
    let ancestor_node_id = req_val(&params, &["ancestro", "ancestor"]);
    let state_filter = req_val(&params, &["estado", "state"]);

    let index_codes = ["rainfall", "rainfall_acc07d", "rainfall_acc15d", "rainfall_acc30d"];
    let mut notes: Vec<String> = Vec::new();
    let mut rows_by_window: BTreeMap<i32, Vec<RainfallRow>> = BTreeMap::new();

    match query_rainfall_rows(
        &state.pool,
        level,
        observed,
        observed,
        &index_codes,
        product,
        product_version,
        aggregation_scope,
        node_ids.as_deref(),
        resolved_version.as_deref(),
        parent_node_id,
        ancestor_node_id,
    )
    .await
    {
        Ok((rows, note)) => {
            if let Some(n) = note {
                notes.push(n);
            }
            for r in rows {
                let w = match r.index_code.as_str() {
                    "rainfall" => Some(1),
                    "rainfall_acc07d" => Some(7),
                    "rainfall_acc15d" => Some(15),
                    "rainfall_acc30d" => Some(30),
                    _ => None,
                };
                if let Some(win) = w {
                    rows_by_window.entry(win).or_default().push(r);
                }
            }
        }
        Err(e) => notes.push(e),
    }

    let versions: Vec<String> = rows_by_window
        .values()
        .flatten()
        .map(|r| r.geometry_version.clone())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();

    let population = if versions.len() == 1 {
        node_population(&state.pool, &versions[0], level).await
    } else {
        HashMap::new()
    };

    struct NodeEntry {
        node_id: String,
        parent_node_id: Option<String>,
        geometry_version: String,
        product: String,
        baseline_product: Option<String>,
        windows: Map<String, Value>,
        classes: HashMap<i32, String>,
        estado: String,
        severidad: i32,
        poblacion: Option<i64>,
    }

    let mut nodes: HashMap<String, NodeEntry> = HashMap::new();
    for (&win, rows) in &rows_by_window {
        for r in rows {
            let entry = nodes.entry(r.node_id.clone()).or_insert_with(|| NodeEntry {
                node_id: r.node_id.clone(),
                parent_node_id: r.parent_node_id.clone(),
                geometry_version: r.geometry_version.clone(),
                product: r.product.clone(),
                baseline_product: if r.baseline_product.is_empty() {
                    None
                } else {
                    Some(r.baseline_product.clone())
                },
                windows: Map::new(),
                classes: HashMap::new(),
                estado: String::new(),
                severidad: 0,
                poblacion: population.get(&r.node_id).copied(),
            });
            let opt_s = |s: &str| {
                if s.is_empty() {
                    Value::Null
                } else {
                    Value::String(s.to_string())
                }
            };
            let w_val = json!({
                "value_mm": r.value_mm,
                "baseline": r.baseline,
                "anomaly": r.anomaly,
                "anomaly_pct": r.anomaly_pct,
                "ratio": r.ratio,
                "percentile": r.percentile,
                "zscore": r.zscore,
                "classification": opt_s(&r.classification),
                "quality": opt_s(&r.quality),
                "valid_area_pct": r.valid_area_pct,
                "missing_reason": opt_s(&r.missing_reason),
            });
            entry.windows.insert(win.to_string(), w_val);
            if ALERT_WINDOWS.contains(&win) {
                let cls = if r.classification.is_empty() {
                    "sin_dato".to_string()
                } else {
                    r.classification.clone()
                };
                entry.classes.insert(win, cls);
            }
        }
    }

    let mut counts: BTreeMap<String, (usize, i64)> = BTreeMap::new();
    for node in nodes.values_mut() {
        node.estado = if node.classes.is_empty() {
            "sin_dato".to_string()
        } else {
            alert_state(&node.classes)
        };
        node.severidad = severity_for_state(&node.estado);
        let bucket = counts.entry(node.estado.clone()).or_insert((0, 0));
        bucket.0 += 1;
        bucket.1 += node.poblacion.unwrap_or(0);
    }

    let mut selected: Vec<&NodeEntry> = nodes
        .values()
        .filter(|n| state_filter.map(|sf| matches_state(&n.estado, sf)).unwrap_or(true))
        .collect();
    selected.sort_by(|a, b| {
        b.severidad
            .cmp(&a.severidad)
            .then_with(|| b.poblacion.unwrap_or(0).cmp(&a.poblacion.unwrap_or(0)))
            .then_with(|| a.node_id.cmp(&b.node_id))
    });
    let total = selected.len();
    selected.truncate(limit);

    let empty_inv = json!({
        "n_proyectos": 0,
        "costo_actualizado": 0.0,
        "devengado": 0.0,
        "pim": 0.0,
        "brecha_financiera": 0.0,
        "avance_costo_pct": null,
        "avance_financiero_pct": null,
    });
    let level_inv = cached_level_investments(&state, level).await;
    let inv_calc_for = selected.len().min(5000);

    let nodos_json: Vec<Value> = selected
        .iter()
        .enumerate()
        .map(|(i, n)| {
            let mut obj = Map::new();
            obj.insert("node_id".to_string(), json!(n.node_id));
            obj.insert("parent_node_id".to_string(), json!(n.parent_node_id));
            obj.insert("windows".to_string(), Value::Object(n.windows.clone()));
            obj.insert("geometry_version".to_string(), json!(n.geometry_version));
            obj.insert("product".to_string(), json!(n.product));
            obj.insert("baseline_product".to_string(), json!(n.baseline_product));
            obj.insert("estado".to_string(), json!(n.estado));
            obj.insert("severidad".to_string(), json!(n.severidad));
            obj.insert("poblacion".to_string(), json!(n.poblacion));
            if i < inv_calc_for {
                let inv = level_inv.get(&n.node_id).unwrap_or(&empty_inv);
                obj.insert("inversiones".to_string(), inv.clone());
            }
            Value::Object(obj)
        })
        .collect();

    let por_estado: Map<String, Value> = counts
        .iter()
        .map(|(k, (n_cnt, pob))| (k.clone(), json!({"nodos": n_cnt, "poblacion": pob})))
        .collect();
    let alert_pop: i64 = counts
        .iter()
        .filter(|(st, _)| severity_for_state(st) > 0)
        .map(|(_, (_, p))| *p)
        .sum();
    let total_pop: i64 = counts.values().map(|(_, p)| *p).sum();
    let ventanas_dias: Vec<i32> = rows_by_window.keys().copied().collect();

    let mut payload = Map::new();
    payload.insert("type".to_string(), json!("TerritorialRainfallMonitor"));
    payload.insert("level".to_string(), json!(level));
    payload.insert("aggregation_mode".to_string(), json!("direct_level"));
    payload.insert("source_method".to_string(), json!("direct_level"));
    payload.insert(
        "fecha".to_string(),
        json!(observed.format("%Y-%m-%d").to_string()),
    );
    payload.insert("ventanas_dias".to_string(), json!(ventanas_dias));
    payload.insert("ventanas_alerta".to_string(), json!(ALERT_WINDOWS));
    payload.insert(
        "umbrales".to_string(),
        json!({
            "spi_empirico": {
                "humedo": 1.0,
                "lluvia_intensa": 1.5,
                "lluvia_extrema": 2.0,
                "sequia_moderada": -1.0,
                "sequia_severa": -1.5,
                "sequia_extrema": -2.0,
            },
            "piso_lluvia_mm_dia": 1.0,
            "baseline_minimo_sequia_mm_dia": 0.5,
            "baseline_bajo_pct_mm_dia": 0.1,
            "referencia": "McKee et al. 1993 (SPI); SPI empírico = Phi^-1(percentil de rango medio)",
        }),
    );
    payload.insert(
        "resumen".to_string(),
        json!({
            "nodos": nodes.len(),
            "por_estado": por_estado,
            "poblacion_en_alerta": alert_pop,
            "poblacion_total": total_pop,
        }),
    );
    payload.insert("n_resultados".to_string(), json!(total));
    payload.insert("inversiones_calculadas_para".to_string(), json!(inv_calc_for));
    payload.insert("nodos".to_string(), Value::Array(nodos_json));
    payload.insert("notas".to_string(), json!(notes));
    payload.insert("available".to_string(), json!(!rows_by_window.is_empty()));
    payload.insert("geometry_versions".to_string(), json!(versions));

    let fcst_ver = versions
        .first()
        .map(|s| s.as_str())
        .or(resolved_version.as_deref());
    let fcst_meta = forecast_summary_metadata(&state.pool, level, fcst_ver).await;
    if fcst_meta
        .get("forecast_available")
        .and_then(|v| v.as_bool())
        .unwrap_or(false)
    {
        for (k, v) in fcst_meta {
            payload.insert(k, v);
        }
    }
    if rows_by_window.is_empty() {
        payload.insert(
            "mensaje".to_string(),
            json!("No hay filas publicadas para esa fecha/nivel; no se inventaron datos de lluvia."),
        );
    }

    json_response(
        &headers,
        &Value::Object(payload),
        "application/json; charset=utf-8",
    )
}

pub async fn rainfall_forecast(
    State(state): State<AppState>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let params = get_query_params(uri.query());
    let raw_level = req_val(&params, &["level", "nivel"]).unwrap_or("");
    let Some(level) = canonical_rain_level(raw_level) else {
        let mut ex = Map::new();
        ex.insert("allowed_levels".to_string(), json!(RAIN_LEVELS));
        return json_error(
            StatusCode::BAD_REQUEST,
            "Nivel territorial no válido.",
            Some(ex),
        );
    };

    let horizon_filter: Option<i32> = match req_val(&params, &["horizon", "horizonte"]) {
        Some(raw_h) => match raw_h.parse::<i32>() {
            Ok(h) if FORECAST_HORIZONS.contains(&h) => Some(h),
            Ok(_) => {
                let mut ex = Map::new();
                ex.insert("allowed_horizons".to_string(), json!(FORECAST_HORIZONS));
                return json_error(StatusCode::BAD_REQUEST, "horizon no válido.", Some(ex));
            }
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "horizon debe ser 1, 3, 7 o 15.",
                    None,
                )
            }
        },
        None => None,
    };

    let raw_issue = req_val(&params, &["issue_date", "fecha_emision"]);
    let raw_issue_clean = if is_latest_token(raw_issue) {
        None
    } else {
        raw_issue
    };
    let issue_date_filter = match parse_iso_date(raw_issue_clean, "issue_date") {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let limit = match req_val(&params, &["limit", "limite"]) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) => v.clamp(1, 5000) as usize,
            Err(_) => {
                return json_error(
                    StatusCode::BAD_REQUEST,
                    "limit debe ser un entero.",
                    None,
                )
            }
        },
        None => 2000,
    };

    let requested_version = req_val(&params, &["version", "geometry_version", "version_geometria"]);
    let resolved_version = match requested_version {
        Some(v) => Some(v.to_string()),
        None => active_geometry_version(&state.pool, level).await,
    };
    let parent_node_id = req_val(&params, &["parent_node_id", "padre", "parent"]);
    let ancestor_node_id = req_val(&params, &["ancestor_node_id", "ancestro", "ancestor"]);
    let model_name_filter = req_val(&params, &["model_name", "modelo"]);
    let node_ids = clean_ids_from_params(&params, Some(level));

    let mut notes: Vec<String> = Vec::new();
    let mut used_version = resolved_version;
    if used_version.is_none() {
        let latest_ver = sqlx::query_scalar::<_, String>(
            "SELECT geometry_version FROM catalog_territorialrainfallforecast WHERE level = $1 ORDER BY issue_date DESC, updated_at DESC LIMIT 1",
        )
        .bind(level)
        .fetch_optional(&state.pool)
        .await
        .ok()
        .flatten();
        if let Some(ref lv) = latest_ver {
            notes.push(format!(
                "Sin T2Geometry activa; se usó la geometry_version más reciente ({lv})."
            ));
        }
        used_version = latest_ver;
    }

    let mut qb_run: QueryBuilder<Postgres> = QueryBuilder::new(
        "SELECT issue_date, issue_cycle, model_name, model_version FROM catalog_territorialrainfallforecast WHERE level = ",
    );
    qb_run.push_bind(level);
    if let Some(ref v) = used_version {
        qb_run.push(" AND geometry_version = ").push_bind(v);
    }
    if let Some(mn) = model_name_filter {
        qb_run.push(" AND model_name = ").push_bind(mn);
    }
    if let Some(id_dt) = issue_date_filter {
        qb_run.push(" AND issue_date = ").push_bind(id_dt);
    }
    qb_run.push(" ORDER BY issue_date DESC, updated_at DESC LIMIT 1");

    let latest_run = qb_run.build().fetch_optional(&state.pool).await.ok().flatten();

    let mut selected_issue_date: Option<NaiveDate> = issue_date_filter;
    let mut selected_cycle: Option<String> = None;
    let mut selected_model: Option<String> = model_name_filter.map(str::to_string);
    let mut selected_model_version: Option<String> = None;

    let mut fcst_rows: Vec<sqlx::postgres::PgRow> = Vec::new();
    if let Some(run) = latest_run {
        let idate: NaiveDate = run.try_get("issue_date").unwrap_or_default();
        let icycle: String = run.try_get("issue_cycle").unwrap_or_default();
        let mname: String = run.try_get("model_name").unwrap_or_default();
        let mver: String = run.try_get("model_version").unwrap_or_default();

        selected_issue_date = Some(idate);
        selected_cycle = Some(icycle.clone());
        selected_model = Some(mname.clone());
        selected_model_version = Some(mver);

        let mut clean_ids = node_ids.unwrap_or_default();
        let mut skip_query = false;
        if let (Some(anc), Some(ref ver)) = (ancestor_node_id, &used_version) {
            let descendants = descendant_node_ids(&state.pool, ver, anc, level).await;
            if clean_ids.is_empty() {
                clean_ids = descendants;
            } else {
                let dset: HashSet<String> = descendants.into_iter().collect();
                clean_ids.retain(|id| dset.contains(id));
            }
            if clean_ids.is_empty() {
                skip_query = true;
            }
        }

        if !skip_query {
            let mut qb: QueryBuilder<Postgres> = QueryBuilder::new(
                "SELECT node_id, parent_node_id, area_km2, horizon_days, target_date, index_code,
                        value_mm, baseline, anomaly, anomaly_pct, ratio, classification,
                        valid_area_pct, n_cells, mixed_product, baseline_product
                 FROM catalog_territorialrainfallforecast
                 WHERE level = ",
            );
            qb.push_bind(level);
            if let Some(ref v) = used_version {
                qb.push(" AND geometry_version = ").push_bind(v);
            }
            qb.push(" AND issue_date = ").push_bind(idate);
            qb.push(" AND issue_cycle = ").push_bind(icycle);
            qb.push(" AND model_name = ").push_bind(mname);
            if let Some(h) = horizon_filter {
                qb.push(" AND horizon_days = ").push_bind(h as i16);
            }
            if let Some(pid) = parent_node_id {
                qb.push(" AND parent_node_id = ").push_bind(pid);
            }
            if !clean_ids.is_empty() {
                qb.push(" AND node_id = ANY(").push_bind(clean_ids).push(")");
            }
            qb.push(" ORDER BY node_id ASC, horizon_days ASC");

            match qb.build().fetch_all(&state.pool).await {
                Ok(rows) => fcst_rows = rows,
                Err(e) => notes.push(format!("No se pudo consultar TerritorialRainfallForecast: {e}.")),
            }
        }
    }

    let observed_cutoff =
        latest_observed_date(&state.pool, level, "rainfall", used_version.as_deref()).await;

    struct FcstNode {
        node_id: String,
        parent_node_id: Option<String>,
        area_km2: Option<f64>,
        horizons: Map<String, Value>,
    }

    let mut by_node: BTreeMap<String, FcstNode> = BTreeMap::new();
    let mut horizons_present: BTreeSet<i32> = BTreeSet::new();
    let mut baseline_products: BTreeSet<String> = BTreeSet::new();
    let mut mixed_flags: Vec<bool> = Vec::new();

    for r in fcst_rows {
        let node_id: String = r.try_get("node_id").unwrap_or_default();
        let parent_node_id: Option<String> = r.try_get("parent_node_id").ok().flatten();
        let area_km2: Option<f64> = r.try_get("area_km2").ok().flatten();
        let horizon_days: i16 = r.try_get("horizon_days").unwrap_or(0);
        let target_date: NaiveDate = r.try_get("target_date").unwrap_or_default();
        let index_code: String = r.try_get("index_code").unwrap_or_default();
        let value_mm: Option<f64> = r.try_get("value_mm").ok().flatten();
        let baseline: Option<f64> = r.try_get("baseline").ok().flatten();
        let anomaly: Option<f64> = r.try_get("anomaly").ok().flatten();
        let anomaly_pct: Option<f64> = r.try_get("anomaly_pct").ok().flatten();
        let ratio: Option<f64> = r.try_get("ratio").ok().flatten();
        let classification: String = r.try_get("classification").unwrap_or_default();
        let valid_area_pct: Option<f64> = r.try_get("valid_area_pct").ok().flatten();
        let n_cells: Option<i32> = r.try_get("n_cells").ok().flatten();
        let mixed_product: bool = r.try_get("mixed_product").unwrap_or(true);
        let baseline_product: String = r.try_get("baseline_product").unwrap_or_default();

        horizons_present.insert(horizon_days as i32);
        if !baseline_product.is_empty() {
            baseline_products.insert(baseline_product);
        }
        mixed_flags.push(mixed_product);

        let entry = by_node.entry(node_id.clone()).or_insert_with(|| FcstNode {
            node_id,
            parent_node_id,
            area_km2,
            horizons: Map::new(),
        });
        entry.horizons.insert(
            horizon_days.to_string(),
            json!({
                "horizon_days": horizon_days,
                "target_date": target_date.format("%Y-%m-%d").to_string(),
                "index_code": index_code,
                "value_mm": value_mm,
                "baseline": baseline,
                "anomaly": anomaly,
                "anomaly_pct": anomaly_pct,
                "ratio": ratio,
                "classification": if classification.is_empty() { Value::Null } else { Value::String(classification) },
                "valid_area_pct": valid_area_pct,
                "n_cells": n_cells,
                "mixed_product": mixed_product,
            }),
        );
    }

    let mut items_vec: Vec<FcstNode> = by_node.into_values().collect();
    items_vec.truncate(limit);
    let item_ids: Vec<String> = items_vec.iter().map(|i| i.node_id.clone()).collect();

    let obs_map = if let (Some(cutoff), false) = (observed_cutoff, item_ids.is_empty()) {
        let obs_indices = ["rainfall", "rainfall_acc07d", "rainfall_acc15d"];
        if let Ok((obs_rows, _)) = query_rainfall_rows(
            &state.pool,
            level,
            cutoff,
            cutoff,
            &obs_indices,
            None,
            None,
            None,
            Some(&item_ids),
            used_version.as_deref(),
            None,
            None,
        )
        .await
        {
            let mut out: HashMap<String, Map<String, Value>> = HashMap::new();
            for row in obs_rows {
                let w_key = match row.index_code.as_str() {
                    "rainfall" => Some("1"),
                    "rainfall_acc07d" => Some("7"),
                    "rainfall_acc15d" => Some("15"),
                    _ => None,
                };
                if let Some(wk) = w_key {
                    out.entry(row.node_id).or_default().insert(
                        wk.to_string(),
                        json!({
                            "observed_date": row.observed_date.format("%Y-%m-%d").to_string(),
                            "index_code": row.index_code,
                            "value_mm": row.value_mm,
                            "baseline": row.baseline,
                            "anomaly": row.anomaly,
                            "anomaly_pct": row.anomaly_pct,
                            "ratio": row.ratio,
                            "classification": if row.classification.is_empty() { Value::Null } else { Value::String(row.classification) },
                            "product": row.product,
                        }),
                    );
                }
            }
            out
        } else {
            HashMap::new()
        }
    } else {
        HashMap::new()
    };

    let items: Vec<Value> = items_vec
        .into_iter()
        .map(|it| {
            let obs_recent = obs_map.get(&it.node_id).cloned().unwrap_or_default();
            json!({
                "node_id": it.node_id,
                "parent_node_id": it.parent_node_id,
                "area_km2": it.area_km2,
                "horizons": it.horizons,
                "observed_recent": obs_recent,
            })
        })
        .collect();

    let horizons_days: Vec<i32> = if !horizons_present.is_empty() {
        horizons_present.into_iter().collect()
    } else if let Some(h) = horizon_filter {
        vec![h]
    } else {
        FORECAST_HORIZONS.to_vec()
    };

    let mut payload = Map::new();
    payload.insert("type".to_string(), json!("TerritorialRainfallForecast"));
    payload.insert("available".to_string(), json!(!items.is_empty()));
    payload.insert("level".to_string(), json!(level));
    payload.insert("aggregation_mode".to_string(), json!("direct_level"));
    payload.insert("source_method".to_string(), json!("direct_level"));
    payload.insert("geometry_version".to_string(), json!(used_version));
    payload.insert(
        "issue_date".to_string(),
        json!(selected_issue_date.map(|d| d.format("%Y-%m-%d").to_string())),
    );
    payload.insert("issue_cycle".to_string(), json!(selected_cycle));
    payload.insert("model_name".to_string(), json!(selected_model));
    payload.insert("model_version".to_string(), json!(selected_model_version));
    payload.insert(
        "observed_cutoff_date".to_string(),
        json!(observed_cutoff.map(|d| d.format("%Y-%m-%d").to_string())),
    );
    payload.insert(
        "mixed_product".to_string(),
        json!(if mixed_flags.is_empty() {
            true
        } else {
            mixed_flags.iter().any(|&b| b)
        }),
    );
    payload.insert(
        "baseline_product".to_string(),
        json!(baseline_products.into_iter().next()),
    );
    payload.insert("horizons_days".to_string(), json!(horizons_days));
    let is_empty = items.is_empty();
    payload.insert("n_items".to_string(), json!(items.len()));
    payload.insert("items".to_string(), Value::Array(items));
    payload.insert("notas".to_string(), json!(notes));
    if is_empty {
        payload.insert(
            "mensaje".to_string(),
            json!("No hay pronóstico publicado para esa consulta; no se inventaron datos."),
        );
    }

    json_response(
        &headers,
        &Value::Object(payload),
        "application/json; charset=utf-8",
    )
}
