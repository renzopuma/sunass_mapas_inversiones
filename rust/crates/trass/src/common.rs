use axum::{
    body::Body,
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::Response,
};
use chrono::NaiveDate;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use sqlx::PgPool;
use std::{
    collections::HashMap,
    sync::{Arc, RwLock},
    time::{Duration, Instant},
};

pub const API_VERSION: &str = "20261230-trass-v1";
pub const CACHE_TTL: Duration = Duration::from_secs(1800);
pub const MAX_EXPORT_ROWS: i64 = 50_000;

/// Metadato estándar de población distrital usada en Propuesta 6.
/// Fuente oficial: INEI - Censo Nacional 2017 (CPV 2017), cargada vía GeoPerú/INEI
/// en `core_territorialindicator`. El frontend debe mostrar esta nota al usuario.
pub fn fuente_poblacion_censo_2017() -> Value {
    json!({
        "nombre": "INEI - Censo Nacional 2017 (CPV 2017)",
        "anio_referencia": 2017,
        "nota_usuario": "Los indicadores per cápita y tasas por cada 10,000 habitantes utilizan la población oficial del Censo Nacional INEI 2017 (CPV 2017)."
    })
}

#[derive(Clone)]
pub struct AppState {
    pub pool: PgPool,
    cache: Arc<RwLock<HashMap<String, (Instant, Vec<u8>)>>>,
}

impl AppState {
    pub fn new(pool: PgPool) -> Self {
        Self {
            pool,
            cache: Arc::new(RwLock::new(HashMap::new())),
        }
    }

    pub fn cache_get(&self, key: &str) -> Option<Vec<u8>> {
        let guard = self.cache.read().ok()?;
        let (ts, bytes) = guard.get(key)?;
        if ts.elapsed() < CACHE_TTL {
            Some(bytes.clone())
        } else {
            None
        }
    }

    pub fn cache_set(&self, key: String, bytes: Vec<u8>) {
        if let Ok(mut guard) = self.cache.write() {
            if guard.len() > 256 {
                guard.retain(|_, (ts, _)| ts.elapsed() < CACHE_TTL);
            }
            guard.insert(key, (Instant::now(), bytes));
        }
    }
}

pub fn apply_common_headers(resp: &mut Response) {
    let h = resp.headers_mut();
    h.insert(
        header::HeaderName::from_static("x-api-version"),
        HeaderValue::from_static(API_VERSION),
    );
    h.insert(
        header::ACCESS_CONTROL_ALLOW_ORIGIN,
        HeaderValue::from_static("*"),
    );
    h.insert(
        header::ACCESS_CONTROL_ALLOW_METHODS,
        HeaderValue::from_static("GET, HEAD, OPTIONS"),
    );
    h.insert(
        header::ACCESS_CONTROL_ALLOW_HEADERS,
        HeaderValue::from_static("Content-Type, Authorization, If-None-Match, X-API-Version"),
    );
}

pub fn options_response() -> Response {
    let mut resp = Response::builder()
        .status(StatusCode::NO_CONTENT)
        .header(header::ALLOW, "GET, HEAD, OPTIONS")
        .body(Body::empty())
        .unwrap();
    apply_common_headers(&mut resp);
    resp
}

pub fn json_error(status: StatusCode, detail: impl Into<String>) -> Response {
    let body = serde_json::to_vec(&json!({
        "detail": detail.into(),
        "api_version": API_VERSION
    }))
    .unwrap_or_else(|_| b"{\"detail\":\"error\"}".to_vec());
    let mut resp = Response::builder()
        .status(status)
        .header(header::CONTENT_TYPE, "application/json; charset=utf-8")
        .body(Body::from(body))
        .unwrap();
    apply_common_headers(&mut resp);
    resp
}

pub fn json_etag_response(
    req_headers: &HeaderMap,
    content_type: &'static str,
    bytes: Vec<u8>,
) -> Response {
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    let digest = hasher.finalize();
    let etag_hex: String = digest.iter().take(12).map(|b| format!("{b:02x}")).collect();
    let etag_quoted = format!("\"{etag_hex}\"");

    if let Some(inm) = req_headers.get(header::IF_NONE_MATCH).and_then(|v| v.to_str().ok()) {
        let trimmed = inm.trim().trim_matches('"');
        if trimmed == etag_hex || inm.trim() == etag_quoted {
            let mut resp = Response::builder()
                .status(StatusCode::NOT_MODIFIED)
                .header(header::ETAG, etag_quoted)
                .header(header::CACHE_CONTROL, "no-cache")
                .body(Body::empty())
                .unwrap();
            apply_common_headers(&mut resp);
            return resp;
        }
    }

    let mut resp = Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, content_type)
        .header(header::ETAG, etag_quoted)
        .header(header::CACHE_CONTROL, "no-cache")
        .body(Body::from(bytes))
        .unwrap();
    apply_common_headers(&mut resp);
    resp
}

pub fn json_response(req_headers: &HeaderMap, payload: &Value) -> Response {
    let bytes = serde_json::to_vec(payload).unwrap_or_else(|_| b"{}".to_vec());
    json_etag_response(req_headers, "application/json; charset=utf-8", bytes)
}

pub fn geojson_response(req_headers: &HeaderMap, payload: &Value) -> Response {
    let bytes = serde_json::to_vec(payload).unwrap_or_else(|_| b"{}".to_vec());
    json_etag_response(req_headers, "application/geo+json; charset=utf-8", bytes)
}

pub fn sanitize_csv_cell(raw: &str) -> String {
    if let Some(first) = raw.chars().next() {
        if matches!(first, '=' | '+' | '-' | '@' | '\t' | '\r') {
            return format!("'{raw}");
        }
    }
    raw.to_string()
}

pub fn csv_response(filename: &str, headers: &[&str], rows: &[Vec<String>]) -> Response {
    let mut wtr = csv::Writer::from_writer(Vec::new());
    let _ = wtr.write_record(headers);
    for row in rows {
        let sanitized: Vec<String> = row.iter().map(|c| sanitize_csv_cell(c)).collect();
        let _ = wtr.write_record(sanitized);
    }
    let body_bytes = wtr.into_inner().unwrap_or_default();
    let mut out = Vec::with_capacity(3 + body_bytes.len());
    out.extend_from_slice(&[0xEF, 0xBB, 0xBF]); // UTF-8 BOM for Excel
    out.extend_from_slice(&body_bytes);

    let disp = format!("attachment; filename=\"{filename}\"");
    let mut resp = Response::builder()
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, "text/csv; charset=utf-8")
        .header(header::CONTENT_DISPOSITION, disp)
        .header(header::CACHE_CONTROL, "no-store")
        .body(Body::from(out))
        .unwrap();
    apply_common_headers(&mut resp);
    resp
}

pub fn parse_opt_date(raw: Option<&str>, field_name: &str) -> Result<Option<NaiveDate>, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    NaiveDate::parse_from_str(s, "%Y-%m-%d")
        .map(Some)
        .map_err(|_| format!("Parámetro '{field_name}' inválido: '{s}'. Se espera YYYY-MM-DD."))
}

pub fn parse_opt_i32(raw: Option<&str>, field_name: &str) -> Result<Option<i32>, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    s.parse::<i32>()
        .map(Some)
        .map_err(|_| format!("Parámetro '{field_name}' inválido: '{s}'."))
}

pub fn parse_opt_year(raw: Option<&str>, field_name: &str) -> Result<Option<i32>, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    if s.eq_ignore_ascii_case("all") || s.eq_ignore_ascii_case("todos") {
        return Ok(None);
    }
    s.parse::<i32>()
        .map(Some)
        .map_err(|_| format!("Parámetro '{field_name}' inválido: '{s}'."))
}

pub fn parse_opt_i64(raw: Option<&str>, field_name: &str) -> Result<Option<i64>, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    s.parse::<i64>()
        .map(Some)
        .map_err(|_| format!("Parámetro '{field_name}' inválido: '{s}'."))
}

pub fn parse_opt_bool(raw: Option<&str>) -> bool {
    raw.map(|s| matches!(s.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes" | "si"))
        .unwrap_or(false)
}

pub fn parse_bool_default(raw: Option<&str>, default: bool) -> bool {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return default;
    };
    match s.to_ascii_lowercase().as_str() {
        "1" | "true" | "yes" | "si" => true,
        "0" | "false" | "no" => false,
        _ => default,
    }
}

pub fn parse_pagination(
    params: &HashMap<String, String>,
    default_limit: i64,
    max_limit: i64,
) -> Result<(i64, i64), String> {
    let limit = match params.get("limit").map(|s| s.trim()).filter(|s| !s.is_empty()) {
        Some(s) => s
            .parse::<i64>()
            .map_err(|_| format!("Parámetro 'limit' inválido: '{s}'."))?
            .clamp(1, max_limit),
        None => default_limit,
    };
    let offset = match params.get("offset").map(|s| s.trim()).filter(|s| !s.is_empty()) {
        Some(s) => s
            .parse::<i64>()
            .map_err(|_| format!("Parámetro 'offset' inválido: '{s}'."))?
            .max(0),
        None => 0,
    };
    Ok((limit, offset))
}

pub fn opt_str<'a>(params: &'a HashMap<String, String>, key: &str) -> Option<&'a str> {
    params.get(key).map(|s| s.trim()).filter(|s| !s.is_empty())
}

pub fn round2(v: f64) -> f64 {
    if !v.is_finite() {
        0.0
    } else {
        (v * 100.0).round() / 100.0
    }
}

pub fn pct(num: f64, den: f64) -> f64 {
    if den <= 0.0 {
        0.0
    } else {
        round2((num / den) * 100.0)
    }
}

pub fn percentile_rank(values: &[f64], target: f64) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    let below = values.iter().filter(|&&v| v < target).count() as f64;
    let equal = values.iter().filter(|&&v| (v - target).abs() < 1e-12).count() as f64;
    round2(((below + 0.5 * equal) / values.len() as f64) * 100.0)
}

pub fn quartiles(values: &[f64]) -> (f64, f64, f64) {
    if values.is_empty() {
        return (0.0, 0.0, 0.0);
    }
    let mut s = values.to_vec();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n = s.len();
    let interp = |p: f64| -> f64 {
        if n == 1 {
            return s[0];
        }
        let pos = p * (n - 1) as f64;
        let lo = pos.floor() as usize;
        let hi = (lo + 1).min(n - 1);
        let frac = pos - lo as f64;
        round2(s[lo] + frac * (s[hi] - s[lo]))
    };
    (interp(0.25), interp(0.50), interp(0.75))
}

pub fn compute_scorecard_compuesto(rev_pct: f64, nul_pct: f64, cumpl_pct: Option<f64>) -> f64 {
    let rev_term = 100.0 - rev_pct.clamp(0.0, 100.0);
    let nul_term = 100.0 - nul_pct.clamp(0.0, 100.0);
    let score = match cumpl_pct {
        Some(c) => 0.50 * rev_term + 0.25 * nul_term + 0.25 * c.clamp(0.0, 100.0),
        // Si la EPS no registra fechas de 1ra instancia, renormaliza pesos sobre reversión (66.7%) y nulidad (33.3%)
        None => (0.50 * rev_term + 0.25 * nul_term) / 0.75,
    };
    round2(score.clamp(0.0, 100.0))
}

pub fn classify_mef_quadrant(
    dev_pc: f64,
    tasa_rec: f64,
    q75_rec: f64,
    q25_dev: f64,
    q75_dev: f64,
) -> &'static str {
    let alto_rec = tasa_rec >= q75_rec && tasa_rec > 0.0;
    if alto_rec && dev_pc <= q25_dev {
        "ZONA_DESATENDIDA"
    } else if alto_rec && dev_pc >= q75_dev {
        "INVERSION_INEFICAZ"
    } else if !alto_rec && dev_pc >= q75_dev {
        "ATENDIDA_ESTABLE"
    } else {
        "BAJA_PRIORIDAD"
    }
}

pub fn db_err(err: sqlx::Error) -> Response {
    json_error(StatusCode::INTERNAL_SERVER_ERROR, format!("Error de base de datos: {err}"))
}

pub fn cache_key(prefix: &str, params: &HashMap<String, String>) -> String {
    let mut pairs: Vec<(&String, &String)> = params.iter().collect();
    pairs.sort_by_key(|(k, _)| *k);
    let mut key = String::from(prefix);
    key.push('?');
    for (k, v) in pairs {
        key.push_str(k);
        key.push('=');
        key.push_str(v);
        key.push('&');
    }
    key
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_opt_year_accepts_all_and_digits() {
        assert_eq!(parse_opt_year(Some("all"), "anio").unwrap(), None);
        assert_eq!(parse_opt_year(Some("ALL"), "anio").unwrap(), None);
        assert_eq!(parse_opt_year(Some("todos"), "anio").unwrap(), None);
        assert_eq!(parse_opt_year(Some("2026"), "anio").unwrap(), Some(2026));
        assert!(parse_opt_year(Some("abc"), "anio").is_err());
    }

    #[test]
    fn test_scorecard_compuesto_renormalizes_when_plazo_missing() {
        assert_eq!(compute_scorecard_compuesto(0.0, 0.0, Some(100.0)), 100.0);
        assert_eq!(compute_scorecard_compuesto(0.0, 0.0, None), 100.0);
        // 50% rev + 0% nul without plazo => (0.5*50 + 0.25*100)/0.75 = 66.67
        assert_eq!(compute_scorecard_compuesto(50.0, 0.0, None), 66.67);
    }

    #[test]
    fn test_fuente_poblacion_censo_2017_metadata() {
        let meta = fuente_poblacion_censo_2017();
        assert_eq!(meta["anio_referencia"], 2017);
        assert!(meta["nota_usuario"].as_str().unwrap().contains("2017"));
    }
}
