pub mod catalogos;
pub mod common;
pub mod focos;
pub mod gsf_mc;
pub mod inversion_conflictividad;
pub mod puente_gsf;
pub mod reincidencia;
pub mod scorecard;

use axum::{
    routing::{get, MethodRouter},
    Router,
};
use common::{options_response, AppState};
use sqlx::PgPool;

fn trass_route(method_router: MethodRouter<AppState>) -> MethodRouter<AppState> {
    method_router.options(|| async { options_response() })
}

/// Mounts all 27 `/api/v1/trass/*` endpoints covering Proposals 1–6.
pub fn router(pool: PgPool) -> Router {
    let state = AppState::new(pool);

    Router::new()
        // Transversal
        .route("/api/v1/trass/catalogos/", trass_route(get(catalogos::get_catalogos)))
        // Propuesta 1: Mapa de calor geoespacial y focos críticos (6)
        .route("/api/v1/trass/focos/resumen/", trass_route(get(focos::get_resumen)))
        .route("/api/v1/trass/focos/mapa.geojson", trass_route(get(focos::get_mapa_geojson)))
        .route("/api/v1/trass/focos/microzonas.geojson", trass_route(get(focos::get_microzonas_geojson)))
        .route("/api/v1/trass/focos/serie-temporal/", trass_route(get(focos::get_serie_temporal)))
        .route("/api/v1/trass/focos/expedientes/", trass_route(get(focos::get_expedientes)))
        .route("/api/v1/trass/focos/expedientes/export.csv", trass_route(get(focos::export_expedientes_csv)))
        // Propuesta 2: Radar de reincidencia por suministro (3)
        .route("/api/v1/trass/reincidencia/resumen/", trass_route(get(reincidencia::get_resumen)))
        .route("/api/v1/trass/reincidencia/puntos-cronicos/", trass_route(get(reincidencia::get_puntos_cronicos)))
        .route(
            "/api/v1/trass/reincidencia/suministros/{eps_id}/{cod_sum}/timeline/",
            trass_route(get(reincidencia::get_suministro_timeline)),
        )
        // Propuesta 3: Scorecard EPS y tasa de reversión (4)
        .route("/api/v1/trass/scorecard/resumen/", trass_route(get(scorecard::get_resumen)))
        .route(
            "/api/v1/trass/scorecard/heatmap-eps-materia/",
            trass_route(get(scorecard::get_heatmap_eps_materia)),
        )
        .route("/api/v1/trass/scorecard/tendencia/", trass_route(get(scorecard::get_tendencia)))
        .route(
            "/api/v1/trass/scorecard/eps/{eps_id}/ficha/",
            trass_route(get(scorecard::get_eps_ficha)),
        )
        // Propuesta 4: Puente inteligente TRASS <-> GSF (3)
        .route("/api/v1/trass/puente-gsf/resumen/", trass_route(get(puente_gsf::get_resumen)))
        .route(
            "/api/v1/trass/puente-gsf/eps/{eps_id}/correlacion/",
            trass_route(get(puente_gsf::get_eps_correlacion)),
        )
        .route("/api/v1/trass/puente-gsf/mapa.geojson", trass_route(get(puente_gsf::get_mapa_geojson)))
        // Propuesta 5: Medidas correctivas, supervisión y SUP_POS (5)
        .route("/api/v1/trass/gsf/resumen/", trass_route(get(gsf_mc::get_resumen)))
        .route("/api/v1/trass/gsf/mc/alertas/", trass_route(get(gsf_mc::get_mc_alertas)))
        .route("/api/v1/trass/gsf/mc/alertas/export.csv", trass_route(get(gsf_mc::export_mc_alertas_csv)))
        .route(
            "/api/v1/trass/gsf/supervision-positiva/",
            trass_route(get(gsf_mc::get_supervision_positiva)),
        )
        .route("/api/v1/trass/gsf/poi-historico/", trass_route(get(gsf_mc::get_poi_historico)))
        // Propuesta 6: Inversión pública saneamiento MEF vs conflictividad (5)
        .route(
            "/api/v1/trass/inversion-conflictividad/resumen/",
            trass_route(get(inversion_conflictividad::get_resumen)),
        )
        .route(
            "/api/v1/trass/inversion-conflictividad/mapa.geojson",
            trass_route(get(inversion_conflictividad::get_mapa_geojson)),
        )
        .route(
            "/api/v1/trass/inversion-conflictividad/evolucion/",
            trass_route(get(inversion_conflictividad::get_evolucion)),
        )
        .route(
            "/api/v1/trass/inversion-conflictividad/ranking/",
            trass_route(get(inversion_conflictividad::get_ranking)),
        )
        .route(
            "/api/v1/trass/inversion-conflictividad/ranking/export.csv",
            trass_route(get(inversion_conflictividad::export_ranking_csv)),
        )
        .with_state(state)
}
