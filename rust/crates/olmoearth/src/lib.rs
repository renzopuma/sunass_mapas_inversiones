pub mod common;
pub mod handlers;
pub mod interrupciones;
pub mod inversiones;
pub mod rainfall;
pub mod t2;

use axum::{
    routing::{get, MethodRouter},
    Router,
};
use common::{options_response, AppState};
use sqlx::PgPool;

fn olmo_route(method_router: MethodRouter<AppState>) -> MethodRouter<AppState> {
    method_router.options(|| async { options_response() })
}

pub fn router(pool: PgPool) -> Router {
    let state = AppState::new(pool);

    Router::new()
        .route(
            "/api/olmoearth/metadata/",
            olmo_route(get(handlers::olmoearth_metadata)),
        )
        .route(
            "/api/olmoearth/search-index/",
            olmo_route(get(handlers::olmoearth_search_index)),
        )
        .route(
            "/api/olmoearth/executive/",
            olmo_route(get(handlers::olmoearth_executive)),
        )
        .route(
            "/api/olmoearth/metrics/rainfall/",
            olmo_route(get(rainfall::rainfall_batch)),
        )
        .route(
            "/api/olmoearth/metrics/rainfall/monitor/",
            olmo_route(get(rainfall::rainfall_monitor)),
        )
        .route(
            "/api/v1/olmoearth/metrics/rainfall/monitor/",
            olmo_route(get(rainfall::rainfall_monitor)),
        )
        .route(
            "/api/olmoearth/metrics/rainfall/forecast/",
            olmo_route(get(rainfall::rainfall_forecast)),
        )
        .route(
            "/api/v1/olmoearth/metrics/rainfall/forecast/",
            olmo_route(get(rainfall::rainfall_forecast)),
        )
        .route(
            "/api/olmoearth/metrics/interrupciones/matriz/",
            olmo_route(get(interrupciones::interrupciones_matriz)),
        )
        .route(
            "/api/v1/olmoearth/metrics/interrupciones/matriz/",
            olmo_route(get(interrupciones::interrupciones_matriz)),
        )
        .route(
            "/api/olmoearth/layers/{view}/",
            olmo_route(get(handlers::olmoearth_layer)),
        )
        .route(
            "/api/olmoearth/voronoi/{id_ccpp}/captured/",
            olmo_route(get(handlers::olmoearth_voronoi_captured)),
        )
        .route(
            "/api/olmoearth/{nivel}/{id_entidad}/metricas/",
            olmo_route(get(handlers::olmoearth_metrics)),
        )
        .route(
            "/api/olmoearth/{nivel}/{id_entidad}/inversiones/",
            olmo_route(get(handlers::olmoearth_inversiones)),
        )
        .route(
            "/api/olmoearth/{nivel}/{id_entidad}/vinculos/",
            olmo_route(get(handlers::olmoearth_vinculos)),
        )
        .route(
            "/api/olmoearth/{nivel}/{id_entidad}/kpis/",
            olmo_route(get(handlers::olmoearth_kpis)),
        )
        .route(
            "/api/olmoearth/cuencas/{codigo_cuenca}/territorio/",
            olmo_route(get(handlers::olmoearth_cuenca_territorio)),
        )
        .with_state(state)
}
