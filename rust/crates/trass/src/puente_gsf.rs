use crate::common::{
    db_err, geojson_response, json_error, json_response, opt_str, parse_bool_default,
    parse_opt_date, parse_opt_i64, parse_opt_year, pct, percentile_rank, round2, API_VERSION,
    AppState,
};
use axum::{
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::Response,
};
use serde_json::{json, Value};
use sqlx::{Postgres, QueryBuilder, Row};
use std::collections::HashMap;

pub async fn get_resumen(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let anio = match parse_opt_year(opt_str(&params, "anio"), "anio") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let desde = match parse_opt_date(opt_str(&params, "desde"), "desde") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let hasta = match parse_opt_date(opt_str(&params, "hasta"), "hasta") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let eps_id = match parse_opt_i64(opt_str(&params, "eps_id"), "eps_id") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let departamento = opt_str(&params, "departamento").map(|s| s.to_uppercase());
    let tipo_prestador = opt_str(&params, "tipo_prestador").unwrap_or("eps").to_lowercase();
    let consolidar = parse_bool_default(opt_str(&params, "consolidar_sedapal"), true);

    let key_expr = if consolidar {
        "p.grupo_matriz"
    } else {
        "p.des_nom_rzn"
    };

    let mut qb = QueryBuilder::<Postgres>::new(format!(
        "WITH trass_agg AS (
            SELECT {key_expr} AS grp,
                   MIN(p.ide_prc)::bigint AS eps_id,
                   BOOL_OR(p.es_no_eps) AS es_no_eps,
                   COUNT(*)::bigint AS res_trass,
                   COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS rev_trass,
                   COALESCE(MODE() WITHIN GROUP (ORDER BY NULLIF(r.departamento, '')), '') AS departamento
            FROM trass_trassresolucion r
            JOIN trass_trasseps p ON p.ide_prc = r.eps_id
            WHERE 1=1 "
    ));
    if let Some(a) = anio {
        qb.push(" AND r.anio = ").push_bind(a as i16);
    }
    if let Some(d) = desde {
        qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    if let Some(eid) = eps_id {
        qb.push(" AND r.eps_id = ").push_bind(eid);
    }
    if let Some(ref dpt) = departamento {
        qb.push(" AND UPPER(r.departamento) = ").push_bind(dpt.clone());
    }
    qb.push(format!(
        " GROUP BY {key_expr}
        ), reinc_agg AS (
            SELECT {key_expr} AS grp,
                   COUNT(*)::bigint AS sum_reinc
            FROM trass_trassreincidenciasuministro rc
            JOIN trass_trasseps p ON p.ide_prc = rc.eps_id
            WHERE rc.ventana_meses = 12
            GROUP BY {key_expr}
        ), sup_agg AS (
            SELECT COALESCE({key_expr}, 'PRESTADORES NO EPS') AS grp,
                   MIN(s.ide_eps)::bigint AS eps_id,
                   BOOL_OR(s.es_no_eps) AS es_no_eps,
                   COUNT(*)::bigint AS n_sup
            FROM trass_gsfexpedientesupervision s
            LEFT JOIN trass_trasseps p ON p.ide_prc = s.ide_eps
            WHERE 1=1 "
    ));
    if let Some(a) = anio {
        qb.push(" AND s.ano = ").push_bind(a as i16);
    }
    if let Some(d) = desde {
        qb.push(" AND (s.fec_expediente >= ").push_bind(d)
            .push(" OR (s.fec_expediente IS NULL AND s.ano >= ").push_bind(d.format("%Y").to_string().parse::<i16>().unwrap_or(2024)).push("))");
    }
    if let Some(h) = hasta {
        qb.push(" AND (s.fec_expediente <= ").push_bind(h)
            .push(" OR (s.fec_expediente IS NULL AND s.ano <= ").push_bind(h.format("%Y").to_string().parse::<i16>().unwrap_or(2026)).push("))");
    }
    if let Some(eid) = eps_id {
        qb.push(" AND s.ide_eps = ").push_bind(eid);
    }
    qb.push(format!(
        " GROUP BY COALESCE({key_expr}, 'PRESTADORES NO EPS')
        ), fis_agg AS (
            SELECT COALESCE({key_expr}, 'PRESTADORES NO EPS') AS grp,
                   COUNT(*)::bigint AS n_fis,
                   COALESCE(SUM(f.numero_mc_impuesto), 0)::bigint AS n_mc,
                   COUNT(*) FILTER (WHERE f.ano_pas IS NOT NULL)::bigint AS n_pas
            FROM trass_gsfexpedientefiscalizacion f
            LEFT JOIN trass_trasseps p ON p.ide_prc = f.ide_eps
            WHERE 1=1 "
    ));
    if let Some(a) = anio {
        qb.push(" AND f.ano = ").push_bind(a as i16);
    }
    if let Some(d) = desde {
        qb.push(" AND (f.fec_inicio >= ").push_bind(d)
            .push(" OR (f.fec_inicio IS NULL AND f.ano >= ").push_bind(d.format("%Y").to_string().parse::<i16>().unwrap_or(2024)).push("))");
    }
    if let Some(h) = hasta {
        qb.push(" AND (f.fec_inicio <= ").push_bind(h)
            .push(" OR (f.fec_inicio IS NULL AND f.ano <= ").push_bind(h.format("%Y").to_string().parse::<i16>().unwrap_or(2026)).push("))");
    }
    if let Some(eid) = eps_id {
        qb.push(" AND f.ide_eps = ").push_bind(eid);
    }
    qb.push(format!(
        " GROUP BY COALESCE({key_expr}, 'PRESTADORES NO EPS')
        )
        SELECT COALESCE(t.grp, s.grp, f.grp) AS grp,
               COALESCE(t.eps_id, s.eps_id) AS eps_id,
               COALESCE(t.es_no_eps, s.es_no_eps, false) AS es_no_eps,
               COALESCE(t.departamento, '') AS departamento,
               COALESCE(t.res_trass, 0)::bigint AS res_trass,
               COALESCE(t.rev_trass, 0)::bigint AS rev_trass,
               COALESCE(rc.sum_reinc, 0)::bigint AS sum_reinc,
               COALESCE(s.n_sup, 0)::bigint AS n_sup,
               COALESCE(f.n_fis, 0)::bigint AS n_fis,
               COALESCE(f.n_mc, 0)::bigint AS n_mc,
               COALESCE(f.n_pas, 0)::bigint AS n_pas
        FROM trass_agg t
        FULL OUTER JOIN sup_agg s ON s.grp = t.grp
        FULL OUTER JOIN fis_agg f ON f.grp = COALESCE(t.grp, s.grp)
        LEFT JOIN reinc_agg rc ON rc.grp = COALESCE(t.grp, s.grp, f.grp)"
    ));

    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };

    struct Entry {
        eps_id: Option<i64>,
        eps: String,
        es_no_eps: bool,
        departamento: String,
        res_trass: i64,
        rev_trass: i64,
        tasa_rev: f64,
        tasa_reinc: f64,
        n_sup: i64,
        n_fis: i64,
        n_mc: i64,
        n_pas: i64,
        irt: f64,
        ratio_gsf: f64,
    }
    let mut entries: Vec<Entry> = Vec::new();
    for r in rows {
        let es_no = r.try_get::<bool, _>("es_no_eps").unwrap_or(false);
        if tipo_prestador == "eps" && es_no {
            continue;
        }
        if tipo_prestador == "no_eps" && !es_no {
            continue;
        }
        let dept_val: String = r.try_get("departamento").unwrap_or_default();
        if let Some(ref dpt) = departamento {
            if !dept_val.eq_ignore_ascii_case(dpt) {
                continue;
            }
        }
        let res_trass: i64 = r.try_get("res_trass").unwrap_or(0);
        let rev_trass: i64 = r.try_get("rev_trass").unwrap_or(0);
        let sum_reinc: i64 = r.try_get("sum_reinc").unwrap_or(0);
        let n_sup: i64 = r.try_get("n_sup").unwrap_or(0);
        let n_fis: i64 = r.try_get("n_fis").unwrap_or(0);
        let n_mc: i64 = r.try_get("n_mc").unwrap_or(0);
        let n_pas: i64 = r.try_get("n_pas").unwrap_or(0);
        entries.push(Entry {
            eps_id: r.try_get("eps_id").ok().flatten(),
            eps: r.try_get("grp").unwrap_or_default(),
            es_no_eps: es_no,
            departamento: r.try_get("departamento").unwrap_or_default(),
            res_trass,
            rev_trass,
            tasa_rev: pct(rev_trass as f64, res_trass as f64),
            tasa_reinc: pct(sum_reinc as f64, res_trass.max(1) as f64).min(100.0),
            n_sup,
            n_fis,
            n_mc,
            n_pas,
            irt: 0.0,
            ratio_gsf: 0.0,
        });
    }

    let max_vol = entries.iter().map(|e| e.res_trass).max().unwrap_or(1).max(1) as f64;
    for e in &mut entries {
        let vol_norm = (e.res_trass as f64 / max_vol) * 100.0;
        e.irt = round2(0.40 * vol_norm + 0.40 * e.tasa_rev + 0.20 * e.tasa_reinc);
        let acciones = (e.n_sup + e.n_fis) as f64;
        let miles = (e.res_trass as f64 / 1000.0).max(0.05);
        e.ratio_gsf = round2(acciones / miles);
    }

    let irt_vals: Vec<f64> = entries.iter().map(|e| e.irt).collect();
    let gsf_vals: Vec<f64> = entries.iter().map(|e| e.ratio_gsf).collect();

    let mut total_res = 0_i64;
    let mut total_rev = 0_i64;
    let mut total_sup = 0_i64;
    let mut total_fis = 0_i64;
    let mut total_mc = 0_i64;
    let mut puntos_ciegos = 0_i64;

    let mut scorecard: Vec<Value> = entries
        .into_iter()
        .map(|e| {
            total_res += e.res_trass;
            total_rev += e.rev_trass;
            total_sup += e.n_sup;
            total_fis += e.n_fis;
            total_mc += e.n_mc;
            let p_irt = percentile_rank(&irt_vals, e.irt);
            let p_gsf = percentile_rank(&gsf_vals, e.ratio_gsf);
            let brecha = round2(p_irt - p_gsf);
            let es_punto_ciego = p_irt >= 60.0 && p_gsf <= 40.0;
            if es_punto_ciego {
                puntos_ciegos += 1;
            }
            json!({
                "eps_id": e.eps_id,
                "eps": e.eps,
                "es_no_eps": e.es_no_eps,
                "departamento": e.departamento,
                "resoluciones_trass": e.res_trass,
                "tasa_reversion_pct": e.tasa_rev,
                "supervisiones": e.n_sup,
                "fiscalizaciones": e.n_fis,
                "acciones_gsf": e.n_sup + e.n_fis,
                "medidas_correctivas": e.n_mc,
                "pas": e.n_pas,
                "irt": e.irt,
                "ratio_cobertura_gsf": e.ratio_gsf,
                "percentil_irt": p_irt,
                "percentil_gsf": p_gsf,
                "brecha_regulatoria": brecha,
                "es_punto_ciego": es_punto_ciego
            })
        })
        .collect();

    scorecard.sort_by(|a, b| {
        b["brecha_regulatoria"]
            .as_f64()
            .unwrap_or(0.0)
            .partial_cmp(&a["brecha_regulatoria"].as_f64().unwrap_or(0.0))
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "consolidar_sedapal": consolidar,
            "tipo_prestador": tipo_prestador,
            "kpis": {
                "resoluciones_trass": total_res,
                "tasa_reversion_promedio_pct": pct(total_rev as f64, total_res as f64),
                "supervisiones_gsf": total_sup,
                "fiscalizaciones_gsf": total_fis,
                "medidas_correctivas_impuestas": total_mc,
                "eps_en_punto_ciego": puntos_ciegos
            },
            "scorecard_comparativo": scorecard
        }),
    )
}

pub async fn get_eps_correlacion(
    State(state): State<AppState>,
    headers: HeaderMap,
    Path(eps_id): Path<i64>,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let consolidar = parse_bool_default(opt_str(&params, "consolidar_sedapal"), false);
    let eps_info = sqlx::query(
        "SELECT des_nom_rzn, grupo_matriz FROM trass_trasseps WHERE ide_prc = $1",
    )
    .bind(eps_id)
    .fetch_optional(&state.pool)
    .await
    .ok()
    .flatten();
    let Some(info) = eps_info else {
        return json_error(StatusCode::NOT_FOUND, "EPS no encontrada.");
    };
    let eps_name: String = info.try_get("des_nom_rzn").unwrap_or_default();
    let grupo: String = info.try_get("grupo_matriz").unwrap_or_default();

    let rows = sqlx::query(
        "WITH ids AS (
            SELECT ide_prc FROM trass_trasseps
            WHERE ($2::bool AND grupo_matriz = $3) OR (NOT $2::bool AND ide_prc = $1)
         ), trass_m AS (
            SELECT TO_CHAR(fec_ing, 'YYYY-MM') AS mes, COUNT(*)::bigint AS apelaciones
            FROM trass_trassexpediente
            WHERE ind_ent_sal = '1' AND eps_id IN (SELECT ide_prc FROM ids)
            GROUP BY 1
         ), sup_m AS (
            SELECT TO_CHAR(fec_expediente, 'YYYY-MM') AS mes, COUNT(*)::bigint AS supervisiones
            FROM trass_gsfexpedientesupervision
            WHERE fec_expediente IS NOT NULL AND ide_eps IN (SELECT ide_prc FROM ids)
            GROUP BY 1
         ), fis_m AS (
            SELECT TO_CHAR(fec_inicio, 'YYYY-MM') AS mes,
                   COUNT(*)::bigint AS fiscalizaciones,
                   COALESCE(SUM(numero_mc_impuesto), 0)::bigint AS mc
            FROM trass_gsfexpedientefiscalizacion
            WHERE fec_inicio IS NOT NULL AND ide_eps IN (SELECT ide_prc FROM ids)
            GROUP BY 1
         )
         SELECT COALESCE(t.mes, s.mes, f.mes) AS mes,
                COALESCE(t.apelaciones, 0)::bigint AS apelaciones,
                COALESCE(s.supervisiones, 0)::bigint AS supervisiones,
                COALESCE(f.fiscalizaciones, 0)::bigint AS fiscalizaciones,
                COALESCE(f.mc, 0)::bigint AS mc
         FROM trass_m t
         FULL OUTER JOIN sup_m s ON s.mes = t.mes
         FULL OUTER JOIN fis_m f ON f.mes = COALESCE(t.mes, s.mes)
         ORDER BY 1",
    )
    .bind(eps_id)
    .bind(consolidar)
    .bind(&grupo)
    .fetch_all(&state.pool)
    .await;

    let rows = match rows {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let serie: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            json!({
                "mes": r.try_get::<String, _>("mes").unwrap_or_default(),
                "apelaciones_trass": r.try_get::<i64, _>("apelaciones").unwrap_or(0),
                "supervisiones_gsf": r.try_get::<i64, _>("supervisiones").unwrap_or(0),
                "fiscalizaciones_gsf": r.try_get::<i64, _>("fiscalizaciones").unwrap_or(0),
                "mc_impuestas": r.try_get::<i64, _>("mc").unwrap_or(0)
            })
        })
        .collect();

    json_response(
        &headers,
        &json!({
            "api_version": API_VERSION,
            "eps_id": eps_id,
            "eps": if consolidar { grupo } else { eps_name },
            "serie_mensual": serie
        }),
    )
}

pub async fn get_mapa_geojson(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<HashMap<String, String>>,
) -> Response {
    let anio = match parse_opt_year(opt_str(&params, "anio"), "anio") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let desde = match parse_opt_date(opt_str(&params, "desde"), "desde") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let hasta = match parse_opt_date(opt_str(&params, "hasta"), "hasta") {
        Ok(v) => v,
        Err(e) => return json_error(StatusCode::BAD_REQUEST, e),
    };
    let mut qb = QueryBuilder::<Postgres>::new(
        "WITH dept_trass AS (
            SELECT UPPER(r.departamento) AS dept,
                   COUNT(*)::bigint AS resoluciones,
                   COUNT(*) FILTER (WHERE r.es_reversion)::bigint AS reversiones
            FROM trass_trassresolucion r
            WHERE r.departamento <> '' ",
    );
    if let Some(a) = anio {
        qb.push(" AND r.anio = ").push_bind(a as i16);
    }
    if let Some(d) = desde {
        qb.push(" AND r.fec_res >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        qb.push(" AND r.fec_res <= ").push_bind(h);
    }
    qb.push(
        " GROUP BY 1
        ), dept_gsf AS (
            SELECT UPPER(COALESCE(u.des_dpt, '')) AS dept,
                   COUNT(DISTINCT s.id)::bigint AS supervisiones
            FROM trass_gsfexpedientesupervision s
            JOIN trass_trasseps p ON p.ide_prc = s.ide_eps
            LEFT JOIN trass_trassubigeo u ON u.ide_ubi = p.ide_ubi
            WHERE 1=1 ",
    );
    if let Some(a) = anio {
        qb.push(" AND s.ano = ").push_bind(a as i16);
    }
    if let Some(d) = desde {
        qb.push(" AND s.fec_expediente >= ").push_bind(d);
    }
    if let Some(h) = hasta {
        qb.push(" AND s.fec_expediente <= ").push_bind(h);
    }
    qb.push(
        " GROUP BY 1
        )
        SELECT t.dept, t.resoluciones, t.reversiones,
               COALESCE(g.supervisiones, 0)::bigint AS supervisiones,
               CASE WHEN au.geometry IS NOT NULL
                    THEN ST_AsGeoJSON(ST_SimplifyPreserveTopology(au.geometry, 0.01), 5)
                    ELSE NULL END AS geojson
        FROM dept_trass t
        LEFT JOIN dept_gsf g ON g.dept = t.dept
        LEFT JOIN core_administrativeunit au
               ON au.level = 'DEPARTMENT'
              AND TRANSLATE(UPPER(au.name), 'ÁÉÍÓÚ', 'AEIOU') =
                  CASE WHEN t.dept LIKE '%CALLAO%' OR t.dept LIKE '%DEL CAL%' THEN 'CALLAO'
                       ELSE TRANSLATE(t.dept, 'ÁÉÍÓÚ', 'AEIOU') END
        ORDER BY t.resoluciones DESC",
    );
    let rows = match qb.build().fetch_all(&state.pool).await {
        Ok(r) => r,
        Err(e) => return db_err(e),
    };
    let mut geometry_available = false;
    let features: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let geom_str: Option<String> = r.try_get("geojson").ok().flatten();
            let geometry = geom_str
                .and_then(|s| serde_json::from_str::<Value>(&s).ok())
                .unwrap_or(Value::Null);
            if !geometry.is_null() {
                geometry_available = true;
            }
            let res: i64 = r.try_get("resoluciones").unwrap_or(0);
            let rev: i64 = r.try_get("reversiones").unwrap_or(0);
            let sup: i64 = r.try_get("supervisiones").unwrap_or(0);
            json!({
                "type": "Feature",
                "id": r.try_get::<String, _>("dept").unwrap_or_default(),
                "geometry": geometry,
                "properties": {
                    "departamento": r.try_get::<String, _>("dept").unwrap_or_default(),
                    "resoluciones_trass": res,
                    "tasa_reversion_pct": pct(rev as f64, res as f64),
                    "supervisiones_gsf": sup
                }
            })
        })
        .collect();

    geojson_response(
        &headers,
        &json!({
            "type": "FeatureCollection",
            "geometry_available": geometry_available,
            "total": features.len(),
            "features": features,
            "api_version": API_VERSION
        }),
    )
}
