use axum::{
    body::Body,
    http::{Request, StatusCode},
};
use rust_olmoearth::{
    common::{canonical_kpi_level, t2_db_nivel, t2_display_nivel},
    interrupciones::normalize_nivel_filter,
    rainfall::canonical_rain_level,
    router,
    t2::{aggregate_t2_territorio, search_index, t2_ccpp_assignment_where, t2_properties},
};
use serde_json::{json, Map, Value};
use sqlx::postgres::PgPoolOptions;
use tower::ServiceExt;

fn lazy_pool() -> sqlx::PgPool {
    PgPoolOptions::new()
        .connect_lazy("postgres://postgres:postgres@localhost:5432/water_monitor")
        .expect("connect_lazy")
}

fn contains_geometry_key(val: &Value) -> bool {
    match val {
        Value::Object(map) => {
            if map.contains_key("geometry") {
                return true;
            }
            map.values().any(contains_geometry_key)
        }
        Value::Array(arr) => arr.iter().any(contains_geometry_key),
        _ => false,
    }
}

#[test]
fn test_search_index_has_no_geometry_and_valid_names() {
    let idx = search_index();
    assert!(!contains_geometry_key(&idx), "search_index must not contain geometry");
    assert!(idx.get("macros").is_some(), "search_index must expose macros");
    assert!(idx.get("axes").is_some(), "search_index must expose axes");
    assert!(idx.get("sites").is_some(), "search_index must expose sites");

    if let Some(sites) = idx.get("sites").and_then(|v| v.as_array()) {
        for site in sites {
            if let Some(nombre) = site.get("nombre_ccpp").and_then(|v| v.as_str()) {
                assert!(!nombre.trim().is_empty(), "nombre_ccpp must be non-empty");
            }
        }
    }
}

#[tokio::test]
async fn test_http_search_index_endpoint_contract_v41() {
    let app = router(lazy_pool());
    let resp = app
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/search-index/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::OK);

    let bytes = axum::body::to_bytes(resp.into_body(), usize::MAX)
        .await
        .expect("body bytes");
    assert!(
        bytes.len() < 500 * 1024,
        "search-index payload {} bytes exceeds 500 KB budget",
        bytes.len()
    );

    let body: Value = serde_json::from_slice(&bytes).expect("valid json");
    assert!(
        !contains_geometry_key(&body),
        "/api/olmoearth/search-index/ must not include geometry"
    );

    let items = body
        .as_array()
        .or_else(|| body.get("items").and_then(|v| v.as_array()))
        .or_else(|| body.get("nodes").and_then(|v| v.as_array()))
        .expect("search-index must return array or items/nodes array");
    for item in items {
        let nombre = item
            .get("nombre")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim();
        assert!(!nombre.is_empty(), "every search-index node must have non-empty nombre");
    }
}

#[test]
fn test_n2_territorial_helpers_and_nombre_propagation() {
    assert_eq!(canonical_kpi_level("nacional"), Some("nacional"));
    assert_eq!(canonical_kpi_level("t2-n1"), Some("n1"));
    assert_eq!(canonical_kpi_level("n1.5"), Some("n1_5"));
    assert_eq!(canonical_kpi_level("t2-n2"), Some("n2"));
    assert_eq!(canonical_kpi_level("invalido"), None);
    assert_eq!(t2_db_nivel("t2-n2"), Some("n2"));
    assert_eq!(t2_display_nivel("t2-n2"), Some("N2"));
    assert_eq!(canonical_rain_level("t2-n2"), Some("t2-n2"));
    assert_eq!(normalize_nivel_filter(Some("t2-n2")).unwrap(), "n2");
    assert!(t2_ccpp_assignment_where("t2-n2", "ICA_2.1.1").is_some());

    let mut p = Map::new();
    p.insert("id_nodo".to_string(), json!("ICA_2.1.1"));
    p.insert("nombre".to_string(), json!("SALAS (Dist. Salas)"));
    p.insert("n_ccpp".to_string(), json!(24));
    p.insert("n_ccpp_urbana".to_string(), json!(4));
    p.insert("n_ccpp_pequena_ciudad".to_string(), json!(2));
    p.insert("pob".to_string(), json!(1850));

    let enriched = t2_properties(&p);
    assert_eq!(
        enriched.get("nombre").and_then(|v| v.as_str()),
        Some("SALAS (Dist. Salas)")
    );
    assert_eq!(
        enriched.get("departamento").and_then(|v| v.as_str()),
        Some("ICA")
    );

    let terr = aggregate_t2_territorio(&[&enriched], Some(1), Some(1), None, None);
    assert_eq!(terr["ccpp_total"], json!(24));
    assert_eq!(terr["rural_total"], json!(18));
    assert_eq!(terr["poblacion_total"], json!(1850));
}
