use crate::db::AppState;
use crate::error::AppError;
use crate::gzip_compress_bytes;
use axum::body::Body;
use axum::extract::{Path, State};
use axum::http::header::{
    CACHE_CONTROL, CONTENT_ENCODING, CONTENT_TYPE, ETAG, IF_NONE_MATCH, VARY,
};
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use rust_olmoearth::common::{accepts_gzip, sha256_etag};
use std::collections::HashMap;
use std::path::{Component, PathBuf};
use std::sync::{LazyLock, RwLock};

#[derive(Clone)]
struct CachedAsset {
    bytes: Vec<u8>,
    gzip: Option<Vec<u8>>,
    etag: String,
    content_type: &'static str,
}

static HOME_CACHE: LazyLock<RwLock<HashMap<PathBuf, CachedAsset>>> =
    LazyLock::new(|| RwLock::new(HashMap::new()));
static STATIC_CACHE: LazyLock<RwLock<HashMap<PathBuf, CachedAsset>>> =
    LazyLock::new(|| RwLock::new(HashMap::new()));

fn dev_no_static_cache() -> bool {
    std::env::var("OLMO_DEV_NO_STATIC_CACHE").ok().as_deref() == Some("1")
}

fn is_compressible_ctype(ctype: &str) -> bool {
    ctype.starts_with("text/")
        || ctype.starts_with("application/javascript")
        || ctype.starts_with("application/json")
        || ctype == "image/svg+xml"
}

fn build_cached_asset(bytes: Vec<u8>, content_type: &'static str) -> CachedAsset {
    let etag = format!("\"{}\"", sha256_etag(&bytes));
    let gzip = if bytes.len() >= 256 && is_compressible_ctype(content_type) {
        gzip_compress_bytes(&bytes)
    } else {
        None
    };
    CachedAsset {
        bytes,
        gzip,
        etag,
        content_type,
    }
}

fn if_none_match_matches(headers: &HeaderMap, etag: &str) -> bool {
    headers
        .get(IF_NONE_MATCH)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|inm| {
            inm.split(',')
                .any(|part| part.trim().trim_start_matches("W/") == etag)
        })
}

fn serve_cached_asset(
    asset: &CachedAsset,
    headers: &HeaderMap,
    cache_control: &'static str,
) -> Response {
    if if_none_match_matches(headers, &asset.etag) {
        let mut resp = Response::new(Body::empty());
        *resp.status_mut() = StatusCode::NOT_MODIFIED;
        resp.headers_mut()
            .insert(CACHE_CONTROL, HeaderValue::from_static(cache_control));
        if let Ok(hv) = HeaderValue::from_str(&asset.etag) {
            resp.headers_mut().insert(ETAG, hv);
        }
        return resp;
    }

    let (body, is_gzip) = if accepts_gzip(headers) {
        if let Some(ref gz) = asset.gzip {
            (Body::from(gz.clone()), true)
        } else {
            (Body::from(asset.bytes.clone()), false)
        }
    } else {
        (Body::from(asset.bytes.clone()), false)
    };

    let mut resp = Response::new(body);
    resp.headers_mut()
        .insert(CONTENT_TYPE, HeaderValue::from_static(asset.content_type));
    resp.headers_mut()
        .insert(CACHE_CONTROL, HeaderValue::from_static(cache_control));
    if let Ok(hv) = HeaderValue::from_str(&asset.etag) {
        resp.headers_mut().insert(ETAG, hv);
    }
    if is_gzip {
        resp.headers_mut()
            .insert(CONTENT_ENCODING, HeaderValue::from_static("gzip"));
        resp.headers_mut()
            .append(VARY, HeaderValue::from_static("accept-encoding"));
    }
    resp
}

fn escape_html_attr(raw: &str) -> String {
    raw.replace('&', "&amp;")
        .replace('"', "&quot;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

pub fn render_home_html(raw_html: &str, maptiler_api_key: Option<&str>) -> String {
    let key = maptiler_api_key.map(escape_html_attr).unwrap_or_default();
    raw_html.replace("{{MAPTILER_API_KEY}}", &key)
}

pub async fn home_handler(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Result<impl IntoResponse, AppError> {
    let bypass = dev_no_static_cache();
    let template_path = &state.config.home_template_path;
    if !bypass {
        if let Ok(guard) = HOME_CACHE.read() {
            if let Some(asset) = guard.get(template_path) {
                return Ok(serve_cached_asset(asset, &headers, "no-cache"));
            }
        }
    }

    let raw = tokio::fs::read_to_string(template_path)
        .await
        .map_err(|e| {
            AppError::Internal(format!(
                "Failed to read home template at {}: {e}",
                template_path.display()
            ))
        })?;
    let html = render_home_html(&raw, state.config.maptiler_api_key.as_deref());
    let asset = build_cached_asset(html.into_bytes(), "text/html; charset=utf-8");
    if !bypass {
        if let Ok(mut guard) = HOME_CACHE.write() {
            guard.insert(template_path.clone(), asset.clone());
        }
    }
    Ok(serve_cached_asset(&asset, &headers, "no-cache"))
}

fn content_type_for_ext(path: &std::path::Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("css") => "text/css; charset=utf-8",
        Some("js" | "mjs") => "application/javascript; charset=utf-8",
        Some("json" | "geojson") => "application/json; charset=utf-8",
        Some("html" | "htm") => "text/html; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg" | "jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("ico") => "image/x-icon",
        Some("woff2") => "font/woff2",
        Some("woff") => "font/woff",
        Some("txt") => "text/plain; charset=utf-8",
        _ => "application/octet-stream",
    }
}

/// Safely resolves a relative static path inside `static_dir`, rejecting traversal.
pub fn resolve_static_path(static_dir: &std::path::Path, rel: &str) -> Option<PathBuf> {
    let rel_path = std::path::Path::new(rel);
    let mut clean = PathBuf::new();
    for comp in rel_path.components() {
        match comp {
            Component::Normal(seg) => clean.push(seg),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => return None,
        }
    }
    Some(static_dir.join(clean))
}

/// Serves `/static/{*path}` with in-memory caching, `ETag`, `If-None-Match` (304),
/// and `Cache-Control: public, max-age=31536000, immutable`.
pub async fn static_handler(
    State(state): State<AppState>,
    Path(rel_path): Path<String>,
    headers: HeaderMap,
) -> Result<Response, AppError> {
    let Some(full_path) = resolve_static_path(&state.config.static_dir, &rel_path) else {
        return Err(AppError::BadRequest("Invalid static asset path".into()));
    };

    let bypass = dev_no_static_cache();
    if !bypass {
        if let Ok(guard) = STATIC_CACHE.read() {
            if let Some(asset) = guard.get(&full_path) {
                return Ok(serve_cached_asset(
                    asset,
                    &headers,
                    "public, max-age=31536000, immutable",
                ));
            }
        }
    }

    let bytes = tokio::fs::read(&full_path)
        .await
        .map_err(|_| AppError::NotFound(format!("Static asset '{rel_path}' not found")))?;

    let ctype = content_type_for_ext(&full_path);
    let asset = build_cached_asset(bytes, ctype);
    if !bypass {
        if let Ok(mut guard) = STATIC_CACHE.write() {
            guard.insert(full_path, asset.clone());
        }
    }
    Ok(serve_cached_asset(
        &asset,
        &headers,
        "public, max-age=31536000, immutable",
    ))
}
