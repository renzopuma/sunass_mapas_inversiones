#![recursion_limit = "256"]

pub mod config;
pub mod contract;
pub mod core_api;
pub mod db;
pub mod error;
pub mod frontend;
pub mod maps_api;
pub mod operator;

use axum::body::Body;
use axum::extract::Request;
use axum::http::header::{CONTENT_ENCODING, CONTENT_LENGTH, VARY};
use axum::http::HeaderValue;
use axum::middleware::{self, Next};
use axum::response::Response;
use axum::routing::get;
use axum::Router;
use db::AppState;
use flate2::write::GzEncoder;
use flate2::Compression;
use http_body_util::BodyExt;
use std::io::Write;
use std::time::Instant;

/// Compresses a byte slice with gzip, returning `None` if compression fails.
pub fn gzip_compress_bytes(raw: &[u8]) -> Option<Vec<u8>> {
    let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
    encoder.write_all(raw).ok()?;
    encoder.finish().ok()
}

/// Mounts `rust_olmoearth::router(pool)` onto the top-level router so all `/api/olmoearth/*`
/// and `/api/v1/olmoearth/*` routes share gzip compression and tracing middleware.
pub fn mount_olmoearth_routes(router: Router, pool: sqlx::PgPool) -> Router {
    rust_olmoearth::common::register_gzip_compressor(gzip_compress_bytes);
    router.merge(rust_olmoearth::router(pool))
}

/// Structured HTTP request/response tracing middleware.
async fn trace_middleware(req: Request, next: Next) -> Response {
    let method = req.method().clone();
    let uri = req.uri().path().to_string();
    let start = Instant::now();
    let resp = next.run(req).await;
    let status = resp.status().as_u16();
    let latency_ms = start.elapsed().as_millis() as u64;
    tracing::info!(
        method = %method,
        path = %uri,
        status = status,
        latency_ms = latency_ms,
        "http_request"
    );
    resp
}

/// Gzip response compression middleware (mirrors `CompressionLayer` gzip behavior).
async fn gzip_middleware(req: Request, next: Next) -> Response {
    let accepts_gzip = rust_olmoearth::common::accepts_gzip(req.headers());

    let resp = next.run(req).await;
    if !accepts_gzip || resp.headers().contains_key(CONTENT_ENCODING) {
        return resp;
    }

    let (mut parts, body) = resp.into_parts();
    let Ok(collected) = body.collect().await else {
        return Response::from_parts(parts, Body::empty());
    };
    let raw = collected.to_bytes();
    if raw.len() < 256 {
        return Response::from_parts(parts, Body::from(raw));
    }

    let Some(compressed) = gzip_compress_bytes(&raw) else {
        return Response::from_parts(parts, Body::from(raw));
    };

    parts.headers.remove(CONTENT_LENGTH);
    parts
        .headers
        .insert(CONTENT_ENCODING, HeaderValue::from_static("gzip"));
    parts
        .headers
        .append(VARY, HeaderValue::from_static("accept-encoding"));
    Response::from_parts(parts, Body::from(compressed))
}

/// Builds the full Axum application router with gzip compression, tracing, static assets,
/// core API, maps API, and OlmoEarth routes.
pub fn build_router(state: AppState) -> Router {
    let pool = state.pool.clone();
    let api_router = core_api::router().merge(maps_api::router());

    let app = Router::new()
        .route("/", get(frontend::home_handler))
        .route("/static/{*path}", get(frontend::static_handler))
        .nest("/api", api_router)
        .with_state(state);

    mount_olmoearth_routes(app, pool.clone())
        .merge(rust_trass::router(pool))
        .layer(middleware::from_fn(gzip_middleware))
        .layer(middleware::from_fn(trace_middleware))
}
