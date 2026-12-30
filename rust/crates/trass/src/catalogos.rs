use crate::common::{
    db_err, fuente_poblacion_censo_2017, json_response, parse_bool_default, pct, API_VERSION,
    AppState,
};
use axum::{
    extract::{Query, State},
    http::HeaderMap,
    response::Response,
};
use serde_json::{json, Value};
use sqlx::Row;
use std::collections::HashMap;

pub async fn get_catalogos(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let consolidar = parse_bool_default(params.get("consolidar_sedapal").map(String::as_str), false);

    let eps_rows = match sqlx::query(
        "SELECT ide_prc, des_nom_rzn, grupo_matriz, es_no_eps
         FROM trass_trasseps
         WHERE des_nom_rzn <> ''
           AND (
                ind_eps = '1'
             OR es_no_eps = true
             OR ide_prc IN (SELECT DISTINCT eps_id FROM trass_trassresolucion WHERE eps_id IS NOT NULL)
           )
         ORDER BY des_nom_rzn",
    )
    .fetch_all(&state.pool)
    .await
    {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let eps: Vec<Value> = if consolidar {
        let mut seen = std::collections::BTreeMap::<String, Value>::new();
        for r in eps_rows {
            let id: i64 = r.try_get("ide_prc").unwrap_or_default();
            let grupo: String = r.try_get("grupo_matriz").unwrap_or_default();
            let is_no: bool = r.try_get("es_no_eps").unwrap_or(false);
            seen.entry(grupo.clone()).or_insert_with(|| {
                json!({
                    "ide_prc": id,
                    "nombre": grupo,
                    "grupo_matriz": grupo,
                    "es_no_eps": is_no
                })
            });
        }
        seen.into_values().collect()
    } else {
        eps_rows
            .into_iter()
            .map(|r| {
                json!({
                    "ide_prc": r.try_get::<i64, _>("ide_prc").unwrap_or_default(),
                    "nombre": r.try_get::<String, _>("des_nom_rzn").unwrap_or_default(),
                    "grupo_matriz": r.try_get::<String, _>("grupo_matriz").unwrap_or_default(),
                    "es_no_eps": r.try_get::<bool, _>("es_no_eps").unwrap_or(false)
                })
            })
            .collect()
    };

    let ubi_rows = sqlx::query(
        "SELECT DISTINCT cod_ubi, des_dpt, des_prv, des_dst
         FROM trass_trassubigeo
         ORDER BY des_dpt, des_prv, des_dst
         LIMIT 2500",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let ubigeos: Vec<Value> = ubi_rows
        .into_iter()
        .map(|r| {
            json!({
                "cod_ubi": r.try_get::<String, _>("cod_ubi").unwrap_or_default(),
                "departamento": r.try_get::<String, _>("des_dpt").unwrap_or_default(),
                "provincia": r.try_get::<String, _>("des_prv").unwrap_or_default(),
                "distrito": r.try_get::<String, _>("des_dst").unwrap_or_default()
            })
        })
        .collect();

    let mat_rows = sqlx::query(
        "SELECT ide_mat_rec, des_mat_rec, categoria_prop6
         FROM trass_trassmateriareclamo
         ORDER BY des_mat_rec",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let materias: Vec<Value> = mat_rows
        .into_iter()
        .map(|r| {
            json!({
                "ide_mat_rec": r.try_get::<String, _>("ide_mat_rec").unwrap_or_default(),
                "des_mat_rec": r.try_get::<String, _>("des_mat_rec").unwrap_or_default(),
                "categoria_prop6": r.try_get::<String, _>("categoria_prop6").unwrap_or_default()
            })
        })
        .collect();

    let tip_rows = sqlx::query(
        "SELECT ide_tip_asu, des_tip_asu FROM trass_trasstipoasunto ORDER BY ide_tip_asu",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let tipos_asunto: Vec<Value> = tip_rows
        .into_iter()
        .map(|r| {
            json!({
                "ide_tip_asu": r.try_get::<i32, _>("ide_tip_asu").unwrap_or_default(),
                "des_tip_asu": r.try_get::<String, _>("des_tip_asu").unwrap_or_default()
            })
        })
        .collect();

    let salas: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT sala FROM trass_trassresolucion WHERE sala <> '' ORDER BY sala",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();

    let estados_mc: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT estado FROM trass_gsfmedidacorrectiva WHERE estado <> '' ORDER BY estado",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();

    let ciclos_sup_pos: Vec<String> = sqlx::query_scalar(
        "SELECT DISTINCT des_per FROM trass_supposciclo WHERE des_per <> '' ORDER BY des_per",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();

    let mef_anios: Vec<i16> = sqlx::query_scalar(
        "SELECT DISTINCT ano_eje FROM trass_mefsaneamientodistritalanual ORDER BY ano_eje",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();

    let sync_rows = sqlx::query(
        "SELECT DISTINCT ON (module) module, status, finished_at, rows_fetched, rows_upserted, summary
         FROM trass_trasssyncrun
         ORDER BY module, started_at DESC",
    )
    .fetch_all(&state.pool)
    .await
    .unwrap_or_default();
    let mut last_sync = serde_json::Map::new();
    for r in sync_rows {
        let m: String = r.try_get("module").unwrap_or_default();
        let fin: Option<chrono::DateTime<chrono::Utc>> = r.try_get("finished_at").ok().flatten();
        last_sync.insert(
            m,
            json!({
                "status": r.try_get::<String, _>("status").unwrap_or_default(),
                "finished_at": fin.map(|d| d.to_rfc3339()),
                "rows_fetched": r.try_get::<i64, _>("rows_fetched").unwrap_or(0),
                "rows_upserted": r.try_get::<i64, _>("rows_upserted").unwrap_or(0),
                "summary": r.try_get::<Value, _>("summary").unwrap_or(json!({}))
            }),
        );
    }

    let cov_row = sqlx::query(
        "SELECT COUNT(*)::bigint AS total,
                COUNT(*) FILTER (WHERE cod_ubi <> '')::bigint AS con_ubi
         FROM trass_trassexpediente",
    )
    .fetch_optional(&state.pool)
    .await
    .ok()
    .flatten();
    let (exp_total, exp_ubi) = cov_row
        .map(|r| {
            (
                r.try_get::<i64, _>("total").unwrap_or(0),
                r.try_get::<i64, _>("con_ubi").unwrap_or(0),
            )
        })
        .unwrap_or((0, 0));

    let payload = json!({
        "api_version": API_VERSION,
        "consolidar_sedapal": consolidar,
        "eps": eps,
        "ubigeos": ubigeos,
        "materias": materias,
        "tipos_asunto": tipos_asunto,
        "salas": salas,
        "estados_mc": estados_mc,
        "ciclos_sup_pos": ciclos_sup_pos,
        "mef_anios_disponibles": mef_anios,
        "fuente_poblacion": fuente_poblacion_censo_2017(),
        "cobertura_ubigeo": {
            "total_expedientes": exp_total,
            "con_ubigeo": exp_ubi,
            "pct": pct(exp_ubi as f64, exp_total as f64)
        },
        "last_sync": last_sync
    });
    json_response(&headers, &payload)
}
