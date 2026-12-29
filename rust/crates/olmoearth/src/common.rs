use axum::{
    body::Body,
    http::{header, HeaderMap, HeaderValue, StatusCode},
    response::Response,
};
use regex::Regex;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use sqlx::PgPool;
use std::{
    collections::{HashMap, HashSet},
    path::PathBuf,
    sync::{Arc, OnceLock, RwLock},
};
use unicode_normalization::UnicodeNormalization;

pub const API_VERSION: &str = "20261102-06";

pub const LIMA_METROPOLITANA_CALLAO: &str = "LIMA METROPOLITANA - CALLAO";
pub const LIMA_REGION_NORTE: &str = "LIMA REGION NORTE";
pub const LIMA_REGION_SUR: &str = "LIMA REGION SUR";
pub const LIMA_NORTE_PROVINCIAS: &[&str] =
    &["BARRANCA", "CAJATAMBO", "CANTA", "HUARAL", "HUAURA", "OYON"];
pub const LIMA_SUR_PROVINCIAS: &[&str] = &["CAÑETE", "HUAROCHIRI", "YAUYOS"];

pub const VALID_MACROS: &[&str] = &["NORTE", "CENTRO", "SUR", "ORIENTE", "LIMA"];

pub const VALID_METRIC_LEVELS: &[&str] = &[
    "macro",
    "macros",
    "region",
    "provincia",
    "eje",
    "voronoi-pc",
    "cuenca",
    "distrito",
    "t2-n1",
    "t2-n1_5",
    "t2-n2",
];

pub const VALID_INVERSION_LEVELS: &[&str] = &[
    "nacional",
    "pais",
    "macro",
    "macros",
    "region",
    "provincia",
    "t2-n1",
    "t2-n1_5",
    "t2-n2",
    "eje",
    "voronoi-pc",
    "distrito",
];

pub const T2_VIEW_IDS: &[&str] = &["t2-n1", "t2-n1_5", "t2-n2"];

pub fn is_t2_view(view: &str) -> bool {
    T2_VIEW_IDS.contains(&view)
}

pub fn base_dir() -> PathBuf {
    static BASE: OnceLock<PathBuf> = OnceLock::new();
    BASE.get_or_init(|| {
        if let Ok(val) = std::env::var("WATER_MONITOR_BASE_DIR") {
            let p = PathBuf::from(val);
            if p.exists() {
                return p;
            }
        }
        let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        for ancestor in cwd.ancestors().take(5) {
            if ancestor.join("data").join("olmoearth").exists() {
                return ancestor.to_path_buf();
            }
        }
        cwd
    })
    .clone()
}

pub fn olmo_dir() -> PathBuf {
    base_dir().join("data").join("olmoearth")
}

pub fn t2_data_dir() -> PathBuf {
    static DIR: OnceLock<PathBuf> = OnceLock::new();
    DIR.get_or_init(|| base_dir().join("data").join("mapa_t2"))
        .clone()
}

pub fn t2_postgis_enabled() -> bool {
    std::env::var("T2_POSTGIS_ENABLED")
        .map(|v| !matches!(v.trim().to_ascii_lowercase().as_str(), "0" | "false" | "no"))
        .unwrap_or(true)
}

pub fn t2_geojson_fallback_enabled() -> bool {
    std::env::var("T2_GEOJSON_FALLBACK_ENABLED")
        .map(|v| !matches!(v.trim().to_ascii_lowercase().as_str(), "0" | "false" | "no"))
        .unwrap_or(true)
}

pub fn macro_by_department() -> &'static HashMap<&'static str, &'static str> {
    static MAP: OnceLock<HashMap<&'static str, &'static str>> = OnceLock::new();
    MAP.get_or_init(|| {
        let mut m = HashMap::new();
        m.insert("ANCASH", "NORTE");
        m.insert("CAJAMARCA", "NORTE");
        m.insert("LA LIBERTAD", "NORTE");
        m.insert("LAMBAYEQUE", "NORTE");
        m.insert("PIURA", "NORTE");
        m.insert("TUMBES", "NORTE");
        m.insert("APURIMAC", "CENTRO");
        m.insert("AYACUCHO", "CENTRO");
        m.insert("HUANCAVELICA", "CENTRO");
        m.insert("HUANUCO", "CENTRO");
        m.insert("JUNIN", "CENTRO");
        m.insert("PASCO", "CENTRO");
        m.insert("AREQUIPA", "SUR");
        m.insert("CUSCO", "SUR");
        m.insert("ICA", "SUR");
        m.insert("MOQUEGUA", "SUR");
        m.insert("PUNO", "SUR");
        m.insert("TACNA", "SUR");
        m.insert("AMAZONAS", "ORIENTE");
        m.insert("LORETO", "ORIENTE");
        m.insert("MADRE DE DIOS", "ORIENTE");
        m.insert("SAN MARTIN", "ORIENTE");
        m.insert("UCAYALI", "ORIENTE");
        m.insert(LIMA_METROPOLITANA_CALLAO, "LIMA");
        m.insert(LIMA_REGION_NORTE, "NORTE");
        m.insert(LIMA_REGION_SUR, "SUR");
        m
    })
}

pub fn t2_unit_prefixes() -> &'static Vec<(String, &'static str)> {
    static PREFIXES: OnceLock<Vec<(String, &'static str)>> = OnceLock::new();
    PREFIXES.get_or_init(|| {
        let mut items: Vec<(String, &'static str)> = macro_by_department()
            .keys()
            .map(|&dept| (dept.replace(' ', "_").replace('-', "_"), dept))
            .collect();
        items.push(("LIMA_METROPOLITANA".to_string(), LIMA_METROPOLITANA_CALLAO));
        items.push(("LIMA_REGION_NORTE".to_string(), LIMA_REGION_NORTE));
        items.push(("LIMA_REGION_SUR".to_string(), LIMA_REGION_SUR));
        // Deduplicate by prefix keeping longest first
        let mut seen = HashSet::new();
        let mut unique = Vec::new();
        items.sort_by(|a, b| b.0.len().cmp(&a.0.len()).then_with(|| a.0.cmp(&b.0)));
        for (p, d) in items {
            if seen.insert(p.clone()) {
                unique.push((p, d));
            }
        }
        unique
    })
}

pub fn region_unit_aliases() -> &'static HashMap<&'static str, Vec<&'static str>> {
    static ALIASES: OnceLock<HashMap<&'static str, Vec<&'static str>>> = OnceLock::new();
    ALIASES.get_or_init(|| {
        let mut m = HashMap::new();
        m.insert("CALLAO", vec!["LIMA_METROPOLITANA_CALLAO", "LIMA_METROPOLITANA"]);
        m.insert("LIMA_PROVINCIAS", vec!["LIMA_REGION_NORTE", "LIMA_REGION_SUR"]);
        m
    })
}

pub fn canonical_view(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "macro" => Some("macro"),
        "macros" => Some("macros"),
        "region" | "regiones" => Some("region"),
        "provincia" | "provincias" => Some("provincia"),
        "eje" | "ejes" => Some("eje"),
        "voronoi-pc" | "voronoi_pc" => Some("voronoi-pc"),
        "t2-n1" | "t2_n1" | "t2n1" => Some("t2-n1"),
        "t2-n1_5" | "t2_n1_5" | "t2-n15" | "t2_n15" | "t2n15" => Some("t2-n1_5"),
        "t2-n2" | "t2_n2" | "t2n2" => Some("t2-n2"),
        _ => None,
    }
}

pub fn canonical_kpi_level(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "nacional" | "pais" => Some("nacional"),
        "macro" | "macros" | "t2-macro" => Some("macro"),
        "region" | "regiones" | "departamento" | "t2-region" => Some("region"),
        "n1" | "t2-n1" => Some("n1"),
        "n1_5" | "n1.5" | "t2-n1_5" | "t2-n15" => Some("n1_5"),
        "n2" | "t2-n2" | "t2_n2" | "t2n2" => Some("n2"),
        _ => None,
    }
}

pub fn t2_db_nivel(level: &str) -> Option<&'static str> {
    match level {
        "t2-macro" => Some("macro"),
        "t2-region" => Some("region"),
        "t2-n1" => Some("n1"),
        "t2-n1_5" => Some("n1_5"),
        "t2-n2" => Some("n2"),
        _ => None,
    }
}

pub fn t2_display_nivel(level: &str) -> Option<&'static str> {
    match level {
        "t2-n1" => Some("N1"),
        "t2-n1_5" => Some("N1.5"),
        "t2-n2" => Some("N2"),
        _ => None,
    }
}

pub fn title_case(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut prev_alpha = false;
    for ch in s.chars() {
        if ch.is_alphabetic() {
            if prev_alpha {
                for lc in ch.to_lowercase() {
                    out.push(lc);
                }
            } else {
                for uc in ch.to_uppercase() {
                    out.push(uc);
                }
            }
            prev_alpha = true;
        } else {
            out.push(ch);
            prev_alpha = false;
        }
    }
    out
}

pub struct ViewDef {
    pub view: &'static str,
    pub label: &'static str,
    pub source: &'static str,
    pub geometry: &'static str,
    pub missing_metrics: &'static [&'static str],
    pub t2_level: Option<&'static str>,
}

pub fn primary_views() -> &'static [&'static str] {
    &["macro", "region", "eje", "voronoi-pc"]
}

pub fn all_view_keys() -> &'static [&'static str] {
    &[
        "macro",
        "region",
        "eje",
        "voronoi-pc",
        "macros",
        "provincia",
        "t2-n1",
        "t2-n1_5",
        "t2-n2",
    ]
}

pub fn view_definition(view: &str) -> Option<ViewDef> {
    match view {
        "macro" => Some(ViewDef {
            view: "macro",
            label: "Macro",
            source: "data/olmoearth/resultados_voronoi/ccpp_puntos.geojson",
            geometry: "Point",
            missing_metrics: &[
                "No hay valor agregado por macro_distrito en el archivo fuente.",
                "La capa se presenta como conteo y ubicación de CCPP, sin score de prioridad.",
            ],
            t2_level: None,
        }),
        "region" => Some(ViewDef {
            view: "region",
            label: "Región",
            source: "data/olmoearth/resultados_voronoi/regiones_olmoearth.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Límites departamentales y subsectores de Lima Región estructurados por macro SUNASS.",
                "La vista muestra presencia territorial y conteos de las otras capas; no calcula una prioridad regional.",
            ],
            t2_level: None,
        }),
        "eje" => Some(ViewDef {
            view: "eje",
            label: "Eje",
            source: "data/olmoearth/resultados_voronoi/ejes_olmoearth.geojson",
            geometry: "Polygon",
            missing_metrics: &[
                "Los campos poblacion_distrital, distritos, provincias y conteos CCPP son atributos de la salida, no un score de prioridad.",
                "No se infiere una recomendación a partir de esos campos.",
            ],
            t2_level: None,
        }),
        "voronoi-pc" => Some(ViewDef {
            view: "voronoi-pc",
            label: "Voronoi PC",
            source: "data/olmoearth/resultados_voronoi/voronoi_ccpp_ejes_olmoearth.geojson",
            geometry: "Polygon",
            missing_metrics: &[
                "El polígono es una celda Voronoi de asignación, no un límite oficial ni una superficie observada.",
                "No hay un valor agregado por celda; se muestran los atributos del CCPP asociado y conteos.",
            ],
            t2_level: None,
        }),
        "macros" => Some(ViewDef {
            view: "macros",
            label: "Macros",
            source: "data/olmoearth/resultados_voronoi/macros_olmoearth.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Ámbitos territoriales macroeconómicos SUNASS / MEF agrupados desde ejes OlmoEarth.",
            ],
            t2_level: None,
        }),
        "provincia" => Some(ViewDef {
            view: "provincia",
            label: "Provincia",
            source: "data/olmoearth/resultados_voronoi/provincias_olmoearth.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Límites provinciales enriquecidos con macro y unidad territorial, sin huecos topológicos.",
            ],
            t2_level: None,
        }),
        "t2-n1" => Some(ViewDef {
            view: "t2-n1",
            label: "T-v2 · N1",
            source: "data/mapa_t2/n1.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Nivel N1 canónico T-v2: entidades canónicas por unidad territorial con trazabilidad a sus fragmentos fuente.",
            ],
            t2_level: Some("N1"),
        }),
        "t2-n1_5" => Some(ViewDef {
            view: "t2-n1_5",
            label: "T-v2 · N1.5",
            source: "data/mapa_t2/n1_5.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Nivel N1.5 auditable: nodos FORMA de profundidad 4 (geometría original).",
            ],
            t2_level: Some("N1.5"),
        }),
        "t2-n2" => Some(ViewDef {
            view: "t2-n2",
            label: "T-v2 · N2",
            source: "data/mapa_t2/n2.geojson",
            geometry: "Polygon/MultiPolygon",
            missing_metrics: &[
                "Nivel N2 T-v2; conserva el padre fragmento y expone n1_canonico para agrupar la exploración.",
            ],
            t2_level: Some("N2"),
        }),
        _ => None,
    }
}

pub fn view_file_path(view: &str, map_mode: bool) -> Option<PathBuf> {
    let olmo = olmo_dir().join("resultados_voronoi");
    let t2 = t2_data_dir();
    let base_path = match view {
        "macro" => olmo.join("ccpp_puntos.geojson"),
        "region" => olmo.join("regiones_olmoearth.geojson"),
        "eje" => olmo.join("ejes_olmoearth.geojson"),
        "voronoi-pc" => olmo.join("voronoi_ccpp_ejes_olmoearth.geojson"),
        "macros" => olmo.join("macros_olmoearth.geojson"),
        "provincia" => olmo.join("provincias_olmoearth.geojson"),
        "t2-n1" => t2.join("n1.geojson"),
        "t2-n1_5" => t2.join("n1_5.geojson"),
        "t2-n2" => t2.join("n2.geojson"),
        _ => return None,
    };
    if map_mode && !is_t2_view(view) {
        let mapa_name = match view {
            "macros" => Some("macros_olmoearth.mapa.geojson"),
            "region" => Some("regiones_olmoearth.mapa.geojson"),
            "provincia" => Some("provincias_olmoearth.mapa.geojson"),
            "eje" => Some("ejes_olmoearth.mapa.geojson"),
            "voronoi-pc" => Some("voronoi_ccpp_ejes_olmoearth.mapa.geojson"),
            "macro" => Some("ccpp_puntos.geojson"),
            _ => None,
        };
        if let Some(name) = mapa_name {
            let p = olmo.join(name);
            if p.exists() {
                return Some(p);
            }
        }
    }
    Some(base_path)
}

pub fn safe_department_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Z0-9][A-Z0-9 ._-]{0,63}$").unwrap())
}

pub fn safe_n1_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Z_]+_[1-5]$").unwrap())
}

pub fn safe_n1_5_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Z_]+_\d+\.G?\d+$").unwrap())
}

/// NFKD normalize, strip combining marks, uppercase and trim — matches Python `_normalize`.
pub fn normalize(value: &str) -> String {
    value
        .nfkd()
        .filter(|c| !unicode_normalization::char::is_combining_mark(*c))
        .collect::<String>()
        .to_uppercase()
        .trim()
        .to_string()
}

pub fn t2_department_from_id(id_nodo: &str) -> Option<&'static str> {
    let normalized_id = id_nodo.to_uppercase();
    for (prefix, dept) in t2_unit_prefixes() {
        if normalized_id == *prefix || normalized_id.starts_with(&format!("{prefix}_")) {
            return Some(dept);
        }
    }
    None
}

pub fn department_map() -> &'static HashMap<String, &'static str> {
    static MAP: OnceLock<HashMap<String, &'static str>> = OnceLock::new();
    MAP.get_or_init(|| {
        let mut m = HashMap::new();
        for &dept in macro_by_department().keys() {
            m.insert(normalize(dept), dept);
        }
        for (prefix, dept) in t2_unit_prefixes() {
            m.insert(normalize(prefix), *dept);
        }
        m.insert(normalize("CALLAO"), LIMA_METROPOLITANA_CALLAO);
        m.insert(normalize("LIMA METROPOLITANA"), LIMA_METROPOLITANA_CALLAO);
        m.insert(normalize("LIMA NORTE"), LIMA_REGION_NORTE);
        m.insert(normalize("LIMA SUR"), LIMA_REGION_SUR);
        m
    })
}

pub fn macro_for_canonical_region(canon: &str) -> Option<&'static str> {
    let m = macro_by_department().get(canon)?;
    match *m {
        "NORTE" => Some("Norte"),
        "CENTRO" => Some("Centro"),
        "SUR" => Some("Sur"),
        "ORIENTE" => Some("Oriente"),
        "LIMA" => Some("Lima"),
        _ => None,
    }
}

pub fn canonical_region(dept_raw: Option<&str>, provincia_raw: Option<&str>) -> String {
    let dept = normalize(dept_raw.unwrap_or(""));
    if dept.is_empty() {
        return String::new();
    }
    if dept == "LIMA" {
        let prov = normalize(provincia_raw.unwrap_or(""));
        if LIMA_NORTE_PROVINCIAS
            .iter()
            .any(|&p| normalize(p) == prov)
        {
            return LIMA_REGION_NORTE.to_string();
        }
        if LIMA_SUR_PROVINCIAS
            .iter()
            .any(|&p| normalize(p) == prov)
            || prov == "IMPERIAL"
        {
            return LIMA_REGION_SUR.to_string();
        }
        return LIMA_METROPOLITANA_CALLAO.to_string();
    }
    if let Some(&canon) = department_map().get(&dept) {
        return canon.to_string();
    }
    dept
}

pub fn normalize_dept_filter(raw: &str) -> String {
    let norm = normalize(raw);
    if let Some(&canon) = department_map().get(&norm) {
        return canon.to_string();
    }
    norm
}

pub fn sha256_etag(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let digest = hasher.finalize();
    let mut hex = String::with_capacity(24);
    for b in &digest[..12] {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{:02x}", b);
    }
    hex
}

fn attach_common_headers(builder: axum::http::response::Builder) -> axum::http::response::Builder {
    builder
        .header("X-API-Version", API_VERSION)
        .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, "*")
        .header(header::ACCESS_CONTROL_ALLOW_METHODS, "GET, HEAD, OPTIONS")
        .header(
            header::ACCESS_CONTROL_ALLOW_HEADERS,
            "Content-Type, Authorization, If-None-Match, X-API-Version",
        )
}

static GZIP_COMPRESSOR: OnceLock<fn(&[u8]) -> Option<Vec<u8>>> = OnceLock::new();

/// Callback indirection keeps `flate2` out of `rust_olmoearth` so this crate stays decoupled.
pub fn register_gzip_compressor(f: fn(&[u8]) -> Option<Vec<u8>>) {
    let _ = GZIP_COMPRESSOR.set(f);
}

pub fn compress_gzip_if_registered(data: &[u8]) -> Option<Vec<u8>> {
    if data.len() < 256 {
        return None;
    }
    GZIP_COMPRESSOR.get().and_then(|f| f(data))
}

pub fn accepts_gzip(req_headers: &HeaderMap) -> bool {
    req_headers
        .get(header::ACCEPT_ENCODING)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|s| s.to_ascii_lowercase().contains("gzip"))
}

/// Builds a response from raw/pre-compressed bytes, handling `If-None-Match` (304)
/// and `Accept-Encoding: gzip` without double-compressing in downstream middleware.
pub fn bytes_response_precompressed(
    req_headers: &HeaderMap,
    raw: &[u8],
    gzip: Option<&[u8]>,
    etag: &str,
    content_type: &str,
) -> Response {
    let if_none_match = req_headers
        .get(header::IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
        .map(|s| s.trim_matches('"'))
        .unwrap_or("");
    let builder = attach_common_headers(Response::builder())
        .header(header::ETAG, format!("\"{etag}\""))
        .header(header::CACHE_CONTROL, "no-cache");

    if !if_none_match.is_empty() && if_none_match == etag {
        return builder
            .status(StatusCode::NOT_MODIFIED)
            .body(Body::empty())
            .unwrap_or_else(|_| Response::new(Body::empty()));
    }

    if accepts_gzip(req_headers) {
        if let Some(gz) = gzip {
            return builder
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, content_type)
                .header(header::CONTENT_ENCODING, "gzip")
                .header(header::VARY, "accept-encoding")
                .body(Body::from(gz.to_vec()))
                .unwrap_or_else(|_| Response::new(Body::empty()));
        }
    }

    builder
        .status(StatusCode::OK)
        .header(header::CONTENT_TYPE, content_type)
        .body(Body::from(raw.to_vec()))
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

pub fn bytes_response(
    req_headers: &HeaderMap,
    body: Vec<u8>,
    etag: &str,
    content_type: &str,
) -> Response {
    bytes_response_precompressed(req_headers, &body, None, etag, content_type)
}

pub fn json_response(req_headers: &HeaderMap, payload: &Value, content_type: &str) -> Response {
    let body = serde_json::to_vec(payload).unwrap_or_else(|_| b"{}".to_vec());
    let etag = sha256_etag(&body);
    bytes_response(req_headers, body, &etag, content_type)
}

pub fn json_error(status: StatusCode, detail: &str, extra: Option<Map<String, Value>>) -> Response {
    let mut map = Map::new();
    map.insert("detail".to_string(), Value::String(detail.to_string()));
    if let Some(ex) = extra {
        for (k, v) in ex {
            map.insert(k, v);
        }
    }
    let body = serde_json::to_vec(&Value::Object(map)).unwrap_or_else(|_| b"{}".to_vec());
    attach_common_headers(Response::builder())
        .status(status)
        .header(header::CONTENT_TYPE, "application/json; charset=utf-8")
        .body(Body::from(body))
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

pub fn options_response() -> Response {
    attach_common_headers(Response::builder())
        .status(StatusCode::NO_CONTENT)
        .header(header::ALLOW, HeaderValue::from_static("GET, HEAD, OPTIONS"))
        .body(Body::empty())
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

pub fn inversiones_nodo_data() -> Option<&'static Value> {
    static DATA: OnceLock<Option<Value>> = OnceLock::new();
    DATA.get_or_init(|| {
        let path = t2_data_dir().join("inversiones_nodo.json");
        let text = std::fs::read_to_string(path).ok()?;
        let val: Value = serde_json::from_str(&text).ok()?;
        if val.get("por_nodo")?.is_object() && val.get("proyectos")?.is_object() {
            Some(val)
        } else {
            None
        }
    })
    .as_ref()
}

pub fn t2_metadata_file() -> &'static Map<String, Value> {
    static META: OnceLock<Map<String, Value>> = OnceLock::new();
    META.get_or_init(|| {
        let path = t2_data_dir().join("indice.json");
        std::fs::read_to_string(path)
            .ok()
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .and_then(|v| v.as_object().cloned())
            .unwrap_or_default()
    })
}

pub type T2LayerCacheKey = (
    String,
    String,
    Option<String>,
    Option<String>,
    bool,
    Option<String>,
    Option<String>,
);

pub type NonT2LayerCacheKey = (
    String,
    Option<String>,
    Option<String>,
    bool,
    Option<String>,
    Option<String>,
);

#[derive(Default)]
pub struct AppCaches {
    pub t2_layers: RwLock<HashMap<T2LayerCacheKey, (Vec<u8>, Option<Vec<u8>>, String)>>,
    pub non_t2_layers: RwLock<HashMap<NonT2LayerCacheKey, (Vec<u8>, String)>>,
    pub level_investments: RwLock<HashMap<String, HashMap<String, Value>>>,
}

#[derive(Clone)]
pub struct AppState {
    pub pool: PgPool,
    pub caches: Arc<AppCaches>,
}

impl AppState {
    pub fn new(pool: PgPool) -> Self {
        Self {
            pool,
            caches: Arc::new(AppCaches::default()),
        }
    }
}

pub fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

pub fn json_round2(v: f64) -> Value {
    json!(round2(v))
}

pub fn get_query_params(raw_query: Option<&str>) -> HashMap<String, Vec<String>> {
    let mut map: HashMap<String, Vec<String>> = HashMap::new();
    let Some(q) = raw_query else {
        return map;
    };
    for (k, v) in form_urlencoded_parse(q) {
        map.entry(k).or_default().push(v);
    }
    map
}

fn form_urlencoded_parse(q: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for pair in q.split('&') {
        if pair.is_empty() {
            continue;
        }
        let mut parts = pair.splitn(2, '=');
        let k = parts.next().unwrap_or("");
        let v = parts.next().unwrap_or("");
        out.push((percent_decode(k), percent_decode(v)));
    }
    out
}

fn percent_decode(s: &str) -> String {
    let s = s.replace('+', " ");
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(h), Some(l)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2])) {
                out.push((h << 4) | l);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}
