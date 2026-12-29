use axum::{
    body::Body,
    http::{header, Request, StatusCode},
};
use rust_olmoearth::{
    common::{
        normalize, t2_department_from_id, API_VERSION, LIMA_METROPOLITANA_CALLAO,
        LIMA_REGION_NORTE, LIMA_REGION_SUR,
    },
    interrupciones::{
        canonical_region, connections_bucket, duration_bucket, normalize_dept_filter,
        normalize_nivel_filter, SEV_GRID,
    },
    inversiones::{
        build_kpi_inversiones, compute_filtered_inversiones, deduplicate_investment_entries,
        ProjectInfo,
    },
    rainfall::{
        alert_state, canonical_rain_level, identify_source_family, normalize_node_id_variants,
        severity_for_state,
    },
    router,
    t2::{aggregate_t2_territorio, canonical_eje_id, t2_ccpp_assignment_where, t2_properties},
};
use serde_json::{json, Map, Value};
use sqlx::postgres::PgPoolOptions;
use std::collections::HashMap;
use tower::ServiceExt;

fn lazy_pool() -> sqlx::PgPool {
    PgPoolOptions::new()
        .connect_lazy("postgres://postgres:postgres@localhost:5432/water_monitor")
        .expect("connect_lazy")
}

async fn read_json(resp: axum::response::Response) -> Value {
    let bytes = axum::body::to_bytes(resp.into_body(), usize::MAX)
        .await
        .expect("body bytes");
    serde_json::from_slice(&bytes).expect("valid json")
}

#[test]
fn test_normalize_and_departments() {
    assert_eq!(normalize("  Áncash "), "ANCASH");
    assert_eq!(normalize("Junín"), "JUNIN");
    assert_eq!(t2_department_from_id("ICA_2"), Some("ICA"));
    assert_eq!(
        t2_department_from_id("LIMA_METROPOLITANA_CALLAO_1"),
        Some(LIMA_METROPOLITANA_CALLAO)
    );
    assert_eq!(
        t2_department_from_id("LIMA_REGION_NORTE_1"),
        Some(LIMA_REGION_NORTE)
    );
    assert_eq!(
        t2_department_from_id("LIMA_REGION_SUR_2"),
        Some(LIMA_REGION_SUR)
    );
    assert_eq!(t2_department_from_id("UNKNOWN_1"), None);
}

#[test]
fn test_normalize_node_id_variants_strips_prefixes() {
    let v1 = normalize_node_id_variants("t2-n1:ICA_2", Some("t2-n1"));
    assert!(v1.contains(&"t2-n1:ICA_2".to_string()));
    assert!(v1.contains(&"ICA_2".to_string()));

    let v2 = normalize_node_id_variants("t2-n15:ICA_2.1", Some("t2-n1_5"));
    assert!(v2.contains(&"ICA_2.1".to_string()));

    let v3 = normalize_node_id_variants("t2-n2:ICA_2.1.3", Some("t2-n2"));
    assert!(v3.contains(&"ICA_2.1.3".to_string()));

    let v4 = normalize_node_id_variants("dept:la libertad", Some("t2-region"));
    assert!(v4.contains(&"LA LIBERTAD".to_string()));
    assert!(v4.contains(&"LA_LIBERTAD".to_string()));

    let v5 = normalize_node_id_variants("dpto:Lima Metropolitana - Callao", Some("t2-region"));
    assert!(v5.contains(&"LIMA METROPOLITANA - CALLAO".to_string()));
    assert!(v5.contains(&"LIMA_METROPOLITANA_CALLAO".to_string()));
}

#[test]
fn test_rainfall_helpers_contract() {
    assert_eq!(canonical_rain_level("t2-nacional"), Some("t2-nacional"));
    assert_eq!(canonical_rain_level("t2-macro"), Some("t2-macro"));
    assert_eq!(canonical_rain_level("t2-region"), Some("t2-region"));
    assert_eq!(canonical_rain_level("t2-n1"), Some("t2-n1"));
    assert_eq!(canonical_rain_level("t2-n1_5"), Some("t2-n1_5"));
    assert_eq!(canonical_rain_level("t2-n15"), Some("t2-n1_5"));
    assert_eq!(canonical_rain_level("t2-n2"), Some("t2-n2"));
    assert_eq!(canonical_rain_level("invalid"), None);

    assert_eq!(identify_source_family("PISCOp-v3.0"), Some("pisco"));
    assert_eq!(identify_source_family("CHIRPS-v3.0-daily-sat"), Some("chirps"));
    assert_eq!(
        identify_source_family("CPC-global-unified-gauge-daily"),
        Some("cpc")
    );
    assert_eq!(identify_source_family("GPM-IMERG-Late"), Some("imerg"));
    assert_eq!(
        identify_source_family("SENAMHI-WCS-monitoreo-precipitacion"),
        Some("senamhi_wcs")
    );

    let mut classes = HashMap::new();
    classes.insert(7, "normal".to_string());
    classes.insert(15, "lluvia_intensa".to_string());
    assert_eq!(alert_state(&classes), "lluvia_intensa");
    assert_eq!(severity_for_state("lluvia_intensa"), 2);
    assert_eq!(severity_for_state("lluvia_extrema"), 3);
    assert_eq!(severity_for_state("sequia_moderada"), 1);
    assert_eq!(severity_for_state("normal"), 0);
}

#[test]
fn test_interrupciones_buckets_and_filters() {
    assert_eq!(
        canonical_region(Some("CALLAO"), None),
        LIMA_METROPOLITANA_CALLAO
    );
    assert_eq!(
        canonical_region(Some("LIMA"), Some("Huaura")),
        LIMA_REGION_NORTE
    );
    assert_eq!(
        canonical_region(Some("LIMA"), Some("Cañete")),
        LIMA_REGION_SUR
    );
    assert_eq!(
        canonical_region(Some("LIMA"), Some("Lima")),
        LIMA_METROPOLITANA_CALLAO
    );
    assert_eq!(canonical_region(Some("Áncash"), None), "ANCASH");

    assert_eq!(normalize_dept_filter("callao"), LIMA_METROPOLITANA_CALLAO);
    assert_eq!(normalize_dept_filter("lima norte"), LIMA_REGION_NORTE);
    assert_eq!(normalize_dept_filter("lima sur"), LIMA_REGION_SUR);

    assert_eq!(duration_bucket(2.0), 0);
    assert_eq!(duration_bucket(6.0), 1);
    assert_eq!(duration_bucket(12.0), 2);
    assert_eq!(duration_bucket(48.0), 3);
    assert_eq!(duration_bucket(100.0), 4);

    assert_eq!(connections_bucket(50.0), 0);
    assert_eq!(connections_bucket(250.0), 1);
    assert_eq!(connections_bucket(1500.0), 2);
    assert_eq!(connections_bucket(5000.0), 3);
    assert_eq!(connections_bucket(25000.0), 4);

    assert_eq!(SEV_GRID[0][0], "Bajo");
    assert_eq!(SEV_GRID[4][4], "Critico");

    assert_eq!(normalize_nivel_filter(Some("dept")).unwrap(), "region");
    assert_eq!(normalize_nivel_filter(Some("macro")).unwrap(), "macro");
    assert_eq!(normalize_nivel_filter(Some("t2-n1")).unwrap(), "n1");
    assert_eq!(normalize_nivel_filter(Some("t2-n15")).unwrap(), "n1_5");
    assert_eq!(normalize_nivel_filter(Some("t2-n2")).unwrap(), "n2");
    assert!(normalize_nivel_filter(Some("bad")).is_err());
}

#[test]
fn test_inversiones_dedupe_and_aggregation() {
    let entries = vec![
        ("1001".to_string(), "distrito".to_string()),
        ("1001".to_string(), "coordenada".to_string()),
        ("1002".to_string(), "ccpp".to_string()),
    ];
    let deduped = deduplicate_investment_entries(&entries);
    assert_eq!(deduped.len(), 2);
    assert_eq!(deduped[0], ("1001".to_string(), "coordenada".to_string()));
    assert_eq!(deduped[1], ("1002".to_string(), "ccpp".to_string()));

    let mut proyectos = HashMap::new();
    proyectos.insert(
        "1001".to_string(),
        ProjectInfo {
            cui: "1001".to_string(),
            nombre: "Agua Potable Ica".to_string(),
            entidad: "MP ICA".to_string(),
            formulador: "MP ICA".to_string(),
            monitorea: "MVCS".to_string(),
            tipo: "PROYECTO".to_string(),
            estado: "ACTIVO".to_string(),
            grupo: "activo".to_string(),
            orden: 1,
            n_nodos: 1,
            funcion: "SANEAMIENTO".to_string(),
            costo_actualizado: Some(1000.0),
            presupuesto_ejecutado: Some(400.0),
            presupuesto_planificado: Some(500.0),
            avance_pct: Some(40.0),
            beneficiarios: Some(250),
        },
    );
    proyectos.insert(
        "1002".to_string(),
        ProjectInfo {
            cui: "1002".to_string(),
            nombre: "Desague Rural".to_string(),
            entidad: "MD SALAS".to_string(),
            formulador: "MD SALAS".to_string(),
            monitorea: "MVCS".to_string(),
            tipo: "IOARR".to_string(),
            estado: "CERRADO".to_string(),
            grupo: "cerrado".to_string(),
            orden: 2,
            n_nodos: 2,
            funcion: "SANEAMIENTO".to_string(),
            costo_actualizado: Some(500.0),
            presupuesto_ejecutado: Some(500.0),
            presupuesto_planificado: Some(500.0),
            avance_pct: Some(100.0),
            beneficiarios: Some(100),
        },
    );

    let agg = compute_filtered_inversiones(&deduped, &proyectos, "", "", "", "");
    assert_eq!(agg.total_proyectos, 2);
    assert_eq!(agg.total_filtrado, 2);
    assert_eq!(agg.costo_actualizado_total, Some(1500.0));
    assert_eq!(agg.presupuesto_ejecutado_total, Some(900.0));
    assert_eq!(agg.pim_total, Some(1000.0));
    assert_eq!(agg.brecha_financiera, Some(600.0));
    assert_eq!(agg.avance_financiero_pct, Some(90.0));
    assert_eq!(agg.avance_costo_pct, Some(60.0));
    assert_eq!(agg.avance_ponderado_pct, Some(60.0));
    assert_eq!(agg.multinodo_count, 1);

    let kpi = build_kpi_inversiones(Some(&agg), 10);
    assert_eq!(kpi["disponible"], json!(true));
    assert_eq!(kpi["pim_por_ccpp"], json!(100.0));
    assert_eq!(kpi["proyectos_por_100_ccpp"], json!(20.0));
}

#[test]
fn test_t2_helpers_and_where_clauses() {
    let mut p = Map::new();
    p.insert("id_nodo".to_string(), json!("ICA_2"));
    p.insert("n_ccpp".to_string(), json!(100));
    p.insert("n_ccpp_urbana".to_string(), json!(30));
    p.insert("n_ccpp_pequena_ciudad".to_string(), json!(10));
    p.insert("pob".to_string(), json!(5000));
    let enriched = t2_properties(&p);
    assert_eq!(enriched.get("departamento").and_then(|v| v.as_str()), Some("ICA"));
    assert_eq!(enriched.get("macro").and_then(|v| v.as_str()), Some("SUR"));

    let terr = aggregate_t2_territorio(&[&enriched], Some(1), Some(3), None, None);
    assert_eq!(terr["ccpp_total"], json!(100));
    assert_eq!(terr["rural_total"], json!(60));
    assert_eq!(terr["ruralidad_pct"], json!(60.0));
    assert_eq!(terr["n_n1"], json!(1));
    assert_eq!(terr["n_n1_5"], json!(3));

    let mut eje_p = Map::new();
    eje_p.insert("departamento".to_string(), json!("Lima Metropolitana - Callao"));
    eje_p.insert("eje_olmo".to_string(), json!(2));
    assert_eq!(canonical_eje_id(&eje_p), "LIMA_METROPOLITANA_CALLAO_2");

    assert!(t2_ccpp_assignment_where("nacional", "PERU").is_some());
    assert!(t2_ccpp_assignment_where("macro", "SUR").is_some());
    assert!(t2_ccpp_assignment_where("region", "ICA").is_some());
    assert!(t2_ccpp_assignment_where("t2-n1", "ICA_2").is_some());
    assert!(t2_ccpp_assignment_where("t2-n1_5", "ICA_2.1").is_some());
    assert!(t2_ccpp_assignment_where("t2-n2", "ICA_2.1.1").is_some());
}

#[tokio::test]
async fn test_router_validation_and_headers() {
    let app = router(lazy_pool());

    // OPTIONS preflight
    let resp = app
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
    assert_eq!(resp.status(), StatusCode::NO_CONTENT);
    assert_eq!(
        resp.headers().get("X-API-Version").unwrap(),
        API_VERSION
    );
    assert_eq!(
        resp.headers().get(header::ACCESS_CONTROL_ALLOW_ORIGIN).unwrap(),
        "*"
    );

    // Invalid layer view -> 404
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/layers/no-existe/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::NOT_FOUND);
    let body = read_json(resp).await;
    assert!(body["allowed_views"].is_array());

    // Invalid n1 filter on t2-n1 -> 400
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/layers/t2-n1/?n1=ICA_2")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // Invalid rainfall level -> 400
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/metrics/rainfall/?nivel=bad")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // Invalid rainfall forecast horizon on both /api/olmoearth and /api/v1/olmoearth -> 400
    for path in [
        "/api/olmoearth/metrics/rainfall/forecast/?nivel=t2-n1&horizon=99",
        "/api/v1/olmoearth/metrics/rainfall/forecast/?nivel=t2-n1&horizon=99",
    ] {
        let resp = app
            .clone()
            .oneshot(Request::builder().uri(path).body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = read_json(resp).await;
        assert_eq!(body["allowed_horizons"], json!([1, 3, 7, 15]));
    }

    // Invalid interrupciones/matriz cell & missing node_id for n1 -> 400
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/v1/olmoearth/metrics/interrupciones/matriz/?cell=9,9")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/metrics/interrupciones/matriz/?nivel=n1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::BAD_REQUEST);

    // Invalid nivel on metricas, inversiones, vinculos, kpis -> 400
    for ep in ["metricas", "inversiones", "vinculos", "kpis"] {
        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri(format!("/api/olmoearth/invalido/ICA_2/{ep}/"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
    }

    // Voronoi captured 404
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/voronoi/DOES_NOT_EXIST/captured/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn test_non_t2_layer_geojson_and_etag_304() {
    let manifest_dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo_root = manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .and_then(|p| p.parent())
        .expect("repo root");
    let macros_path = repo_root.join("data/olmoearth/resultados_voronoi/macros_olmoearth.mapa.geojson");
    assert!(
        macros_path.is_file(),
        "expected tracked runtime GeoJSON at {}",
        macros_path.display()
    );
    std::env::set_var("WATER_MONITOR_BASE_DIR", repo_root);

    let app = router(lazy_pool());
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/layers/macros/")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    let etag = resp
        .headers()
        .get(header::ETAG)
        .unwrap()
        .to_str()
        .unwrap()
        .to_string();
    let body = read_json(resp).await;
    assert_eq!(body["type"], json!("FeatureCollection"));
    assert_eq!(body["view"], json!("macros"));
    assert!(body["total"].as_u64().unwrap_or(0) > 0);

    // If-None-Match -> 304 Not Modified
    let resp_304 = app
        .oneshot(
            Request::builder()
                .uri("/api/olmoearth/layers/macros/")
                .header(header::IF_NONE_MATCH, etag)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp_304.status(), StatusCode::NOT_MODIFIED);
}
