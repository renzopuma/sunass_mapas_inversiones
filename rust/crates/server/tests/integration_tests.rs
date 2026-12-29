use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use flate2::read::GzDecoder;
use http_body_util::BodyExt;
use serde_json::{json, Map, Value};
use sqlx::postgres::PgPoolOptions;
use std::io::Read;
use std::path::PathBuf;
use tower::ServiceExt;
use water_monitor_server::build_router;
use water_monitor_server::config::{normalize_database_url, Config};
use water_monitor_server::contract::{
    build_metric, calculate_service_metric, compute_priority, extract_devengado_info,
    parse_mef_payload, MetricParams, PriorityInput,
};
use water_monitor_server::db::AppState;
use water_monitor_server::frontend::{render_home_html, resolve_static_path};
use water_monitor_server::operator::{detect_operator, detect_operator_for_cp};

fn test_config() -> Config {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo_root = manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .expect("repo root");
    Config {
        host: "127.0.0.1".into(),
        port: 8081,
        database_url: "postgres://water_monitor:water_monitor@127.0.0.1:5432/water_monitor".into(),
        db_max_connections: 1,
        static_dir: repo_root.join("frontend"),
        home_template_path: repo_root.join("frontend/index.html"),
        maptiler_api_key: None,
        log_format: "json".into(),
    }
}

fn test_app() -> axum::Router {
    let cfg = test_config();
    let pool = PgPoolOptions::new()
        .max_connections(1)
        .connect_lazy(&cfg.database_url)
        .expect("lazy pool");
    let state = AppState::new(pool, cfg);
    build_router(state)
}

#[test]
fn test_normalize_database_url() {
    assert_eq!(
        normalize_database_url("postgis://user:pass@db:5432/wm"),
        "postgres://user:pass@db:5432/wm"
    );
    assert_eq!(
        normalize_database_url("postgres://user:pass@db:5432/wm"),
        "postgres://user:pass@db:5432/wm"
    );
}

#[test]
fn test_render_home_html_injects_runtime_config() {
    let cfg = test_config();
    let raw = std::fs::read_to_string(&cfg.home_template_path).expect("read frontend/index.html");
    let rendered = render_home_html(&raw, Some("test-key-123"));
    assert!(!rendered.contains("{% load static %}"));
    assert!(!rendered.contains("{% static"));
    assert!(!rendered.contains("{{MAPTILER_API_KEY}}"));
    assert!(rendered.contains("content=\"test-key-123\""));
    assert!(rendered.contains("/static/css/tokens.css"));
    assert!(rendered.contains("/static/js/main.js"));
}

#[test]
fn test_resolve_static_path_blocks_traversal() {
    let base = PathBuf::from("/opt/app/frontend");
    assert!(resolve_static_path(&base, "../../etc/passwd").is_none());
    assert!(resolve_static_path(&base, "/etc/passwd").is_none());
    assert_eq!(
        resolve_static_path(&base, "css/tokens.css"),
        Some(PathBuf::from("/opt/app/frontend/css/tokens.css"))
    );
}

#[test]
fn test_metric_contract_rules() {
    let m_zero = build_metric(MetricParams {
        numerator: Some(10.0),
        denominator: Some(0.0),
        n_total: Some(5),
        n_with_value: Some(0),
        ..Default::default()
    });
    assert_eq!(m_zero["value"], Value::Null);
    assert_eq!(m_zero["missing_reason"], json!("NO_CALCULABLE"));
    assert_eq!(m_zero["coverage_pct"], json!(0.0));

    let m_ok = build_metric(MetricParams {
        numerator: Some(25.0),
        denominator: Some(100.0),
        n_total: Some(10),
        n_with_value: Some(8),
        ..Default::default()
    });
    assert_eq!(m_ok["value"], json!(25.0));
    assert_eq!(m_ok["coverage_pct"], json!(80.0));
    assert_eq!(m_ok["missing_reason"], Value::Null);
}

#[test]
fn test_calculate_service_metric() {
    let rows = vec![(Some(100), Some(80.0)), (Some(20), Some(50.0))];
    let m = calculate_service_metric(&rows, 3, "DEPARTMENT", "01", "AMAZONAS");
    // deficit = 100*0.20 + 20*0.50 = 30; total = 120 => 25.0%
    assert_eq!(m["value"], json!(25.0));
    assert_eq!(m["n_ccpp_muestra_pequena"], json!(1));
    assert_eq!(m["missing_reason"], Value::Null);

    let small_rows = vec![(Some(10), Some(50.0))];
    let m_small = calculate_service_metric(&small_rows, 1, "DISTRICT", "010101", "CHACHAPOYAS");
    assert_eq!(m_small["missing_reason"], json!("MUESTRA_INSUFICIENTE"));
}

#[test]
fn test_compute_priority() {
    let res = compute_priority(&PriorityInput {
        agua_red_publica_pct: Some(10.0),
        desague_red_publica_pct: Some(10.0),
        nbi_poblacion_al_menos_una_pct: Some(80.0),
        sin_disposicion_sanitaria_pct: None,
        educacion_baja_25mas_pct: Some(40.0),
        has_censo: true,
        cuenca_nombre: Some("Marañón".into()),
        cuenca_bivar_cls: Some(16),
        active_projects: 0,
    });
    assert_eq!(res["urgency"], json!("CRITICA"));
    assert_eq!(res["formula_version"], json!("decision-tree-2026-v2"));
    assert!(res["score"].as_f64().unwrap() >= 75.0);
}

#[test]
fn test_extract_devengado_and_parse_mef() {
    let mut raw = Map::new();
    raw.insert("DEVEN_ACUMUL_ANIO_ANT".into(), json!(100.0));
    raw.insert("DEV_ANIO_ACTUAL".into(), json!(50.0));
    raw.insert("NUM_HABITANTES_BENEF".into(), json!("500"));
    raw.insert("TIENE_F8".into(), json!("SI"));

    let info = extract_devengado_info(Some(300.0), None, &raw);
    assert_eq!(info.devengado_acumulado, Some(150.0));
    assert_eq!(info.avance_financiero_calculado, json!(50.0));

    let dubious = extract_devengado_info(Some(100.0), Some(120.0), &raw);
    assert_eq!(dubious.avance_financiero_calculado, json!("DATO_DUDOSO"));

    let mef = parse_mef_payload(&raw);
    assert_eq!(mef["beneficiarios_declarados"], json!(500));
    assert_eq!(mef["tiene_f8"], json!(true));
}

#[test]
fn test_operator_detection() {
    let op_eps = detect_operator(
        "SEDAPAL S.A.",
        "AMPLIACION REDES DE AGUA POTABLE",
        "",
        "LIMA",
        "LIMA",
        "COMAS",
        "GN",
        &Map::new(),
    );
    assert_eq!(op_eps["tipo_prestador"], json!("EPS"));

    let op_jass = detect_operator(
        "MUNICIPALIDAD DISTRITAL DE CHACHAPOYAS",
        "MEJORAMIENTO DEL SISTEMA DE AGUA POTABLE EN EL CASERIO SAN JUAN",
        "",
        "AMAZONAS",
        "CHACHAPOYAS",
        "CHACHAPOYAS",
        "GL",
        &Map::new(),
    );
    assert_eq!(op_jass["tipo_prestador"], json!("JASS"));

    let cp_eps = detect_operator_for_cp(Some("Lima"), Some(50000), Some("LIMA"), Some("LIMA"), Some("LIMA"));
    assert_eq!(cp_eps["tipo_prestador"], json!("EPS"));

    let cp_jass = detect_operator_for_cp(Some("Anexo Alto"), Some(350), Some("LIMA"), Some("YAUYOS"), Some("LARAOS"));
    assert_eq!(cp_jass["tipo_prestador"], json!("JASS"));
}

#[tokio::test]
async fn test_router_home_and_gzip() {
    let app = test_app();
    let req = Request::builder()
        .uri("/")
        .header(header::ACCEPT_ENCODING, "gzip")
        .body(Body::empty())
        .unwrap();

    let resp = app.oneshot(req).await.unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    assert_eq!(
        resp.headers().get(header::CACHE_CONTROL).unwrap(),
        "no-cache"
    );
    assert_eq!(resp.headers().get(header::CONTENT_ENCODING).unwrap(), "gzip");

    let bytes = resp.into_body().collect().await.unwrap().to_bytes();
    let mut decoder = GzDecoder::new(&bytes[..]);
    let mut html = String::new();
    decoder.read_to_string(&mut html).unwrap();
    assert!(html.contains("<title>Decisiones territoriales"));
    assert!(!html.contains("{% static"));
}

#[tokio::test]
async fn test_router_static_etag_and_304() {
    let app = test_app();
    let req = Request::builder()
        .uri("/static/css/tokens.css")
        .body(Body::empty())
        .unwrap();
    let resp = app.clone().oneshot(req).await.unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    assert_eq!(
        resp.headers().get(header::CACHE_CONTROL).unwrap(),
        "public, max-age=31536000, immutable"
    );
    let etag = resp.headers().get(header::ETAG).unwrap().to_str().unwrap().to_string();

    let req_304 = Request::builder()
        .uri("/static/css/tokens.css")
        .header(header::IF_NONE_MATCH, etag)
        .body(Body::empty())
        .unwrap();
    let resp_304 = app.oneshot(req_304).await.unwrap();
    assert_eq!(resp_304.status(), StatusCode::NOT_MODIFIED);
}

#[tokio::test]
async fn test_router_api_validation_and_operators() {
    let app = test_app();

    let resp_ops = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/proyectos/operadores/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_ops.status(), StatusCode::OK);
    let body = resp_ops.into_body().collect().await.unwrap().to_bytes();
    let json_val: Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json_val["results"].as_array().unwrap().len(), 6);

    let resp_bad_terr = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/analytics/territorio/?nivel=INVALID&codigo=01")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_bad_terr.status(), StatusCode::BAD_REQUEST);

    let resp_bad_lote = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/analytics/territorio-lote/?nivel=DEPARTMENT&padre=01")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_bad_lote.status(), StatusCode::BAD_REQUEST);

    let resp_bad_ccpp_map = app
        .oneshot(
            Request::builder()
                .uri("/api/maps/ccpp-choropleth.geojson")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_bad_ccpp_map.status(), StatusCode::BAD_REQUEST);
}

#[tokio::test]
async fn test_router_olmoearth_mounted() {
    let app = test_app();

    let resp_opt = app
        .clone()
        .oneshot(
            Request::builder()
                .method("OPTIONS")
                .uri("/api/olmoearth/metadata/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_opt.status(), StatusCode::NO_CONTENT);

    let resp_bad_layer = app
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/layers/invalid_view/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_bad_layer.status(), StatusCode::NOT_FOUND);
    assert!(resp_bad_layer.headers().get("x-api-version").is_some());
}
