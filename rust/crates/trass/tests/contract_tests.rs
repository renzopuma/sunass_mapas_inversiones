use axum::{
    body::Body,
    http::{header, Request, StatusCode},
};
use rust_trass::{
    common::{
        classify_mef_quadrant, compute_scorecard_compuesto, percentile_rank, quartiles,
        sanitize_csv_cell, API_VERSION,
    },
    router,
};
use sqlx::postgres::PgPoolOptions;
use tower::ServiceExt;

fn lazy_pool() -> sqlx::PgPool {
    PgPoolOptions::new()
        .connect_lazy("postgres://postgres:postgres@localhost:5432/water_monitor")
        .expect("connect_lazy")
}

#[test]
fn test_sanitize_csv_cell_prevents_formula_injection() {
    assert_eq!(sanitize_csv_cell("=CMD()"), "'=CMD()");
    assert_eq!(sanitize_csv_cell("+1+2"), "'+1+2");
    assert_eq!(sanitize_csv_cell("-100"), "'-100");
    assert_eq!(sanitize_csv_cell("@SUM(A1)"), "'@SUM(A1)");
    assert_eq!(sanitize_csv_cell("EPS GRAU S.A."), "EPS GRAU S.A.");
}

#[test]
fn test_math_helpers() {
    assert_eq!(compute_scorecard_compuesto(0.0, 0.0, 100.0), 100.0);
    assert_eq!(compute_scorecard_compuesto(100.0, 100.0, 0.0), 0.0);
    let (q25, q50, q75) = quartiles(&[10.0, 20.0, 30.0, 40.0]);
    assert!(q25 <= q50 && q50 <= q75);
    assert_eq!(classify_mef_quadrant(5.0, 50.0, 40.0, 10.0, 30.0), "ZONA_DESATENDIDA");
    assert_eq!(classify_mef_quadrant(50.0, 50.0, 40.0, 10.0, 30.0), "INVERSION_INEFICAZ");
    assert_eq!(classify_mef_quadrant(50.0, 5.0, 40.0, 10.0, 30.0), "ATENDIDA_ESTABLE");
    assert!(percentile_rank(&[10.0, 20.0, 30.0], 30.0) > 70.0);
}

#[tokio::test]
async fn test_options_preflight_and_headers_on_trass_routes() {
    let app = router(lazy_pool());
    let paths = [
        "/api/v1/trass/catalogos/",
        "/api/v1/trass/focos/resumen/",
        "/api/v1/trass/focos/mapa.geojson",
        "/api/v1/trass/reincidencia/resumen/",
        "/api/v1/trass/scorecard/resumen/",
        "/api/v1/trass/puente-gsf/resumen/",
        "/api/v1/trass/gsf/resumen/",
        "/api/v1/trass/inversion-conflictividad/resumen/",
    ];
    for path in paths {
        let req = Request::builder()
            .method("OPTIONS")
            .uri(path)
            .body(Body::empty())
            .unwrap();
        let resp = app.clone().oneshot(req).await.unwrap();
        assert_eq!(resp.status(), StatusCode::NO_CONTENT, "OPTIONS failed for {path}");
        assert_eq!(
            resp.headers().get("x-api-version").and_then(|v| v.to_str().ok()),
            Some(API_VERSION)
        );
        assert_eq!(
            resp.headers()
                .get(header::ACCESS_CONTROL_ALLOW_ORIGIN)
                .and_then(|v| v.to_str().ok()),
            Some("*")
        );
    }
}

#[tokio::test]
async fn test_invalid_query_params_return_400() {
    let app = router(lazy_pool());
    let bad_urls = [
        "/api/v1/trass/focos/resumen/?desde=not-a-date",
        "/api/v1/trass/focos/mapa.geojson?nivel=PLANET",
        "/api/v1/trass/focos/serie-temporal/?granularidad=diaria",
        "/api/v1/trass/reincidencia/resumen/?ventana=99m",
        "/api/v1/trass/scorecard/tendencia/?granularidad=anual",
        "/api/v1/trass/inversion-conflictividad/resumen/?nivel_gobierno=XYZ",
        "/api/v1/trass/inversion-conflictividad/mapa.geojson?nivel=PROVINCE",
        "/api/v1/trass/inversion-conflictividad/evolucion/?granularidad=semanal",
    ];
    for url in bad_urls {
        let req = Request::builder().uri(url).body(Body::empty()).unwrap();
        let resp = app.clone().oneshot(req).await.unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST, "expected 400 for {url}");
        let body = axum::body::to_bytes(resp.into_body(), usize::MAX).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert!(json.get("detail").is_some(), "expected detail field for {url}");
    }
}
