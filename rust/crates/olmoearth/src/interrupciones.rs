pub use crate::common::{canonical_region, macro_for_canonical_region, normalize_dept_filter};
use crate::common::{get_query_params, json_error, json_response, normalize, round2, title_case, AppState};
use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::Response,
};
use chrono::{DateTime, Datelike, FixedOffset, NaiveDate, NaiveTime, TimeZone, Utc};
use serde_json::{json, Map, Value};
use sqlx::{PgPool, Row};
use std::collections::{BTreeSet, HashMap, HashSet};

pub const MACROS_ORDER: &[&str] = &["Norte", "Centro", "Sur", "Oriente", "Lima"];

pub const SEV_GRID: [[&str; 5]; 5] = [
    ["Bajo", "Bajo", "Medio", "Medio", "Alto"],
    ["Bajo", "Medio", "Medio", "Alto", "Critico"],
    ["Medio", "Medio", "Alto", "Critico", "Critico"],
    ["Medio", "Alto", "Critico", "Critico", "Critico"],
    ["Alto", "Critico", "Critico", "Critico", "Critico"],
];

pub const ROW_LABELS: [&str; 5] = ["< 4 h", "4–8 h", "8–24 h", "1–3 días", "> 3 días"];
pub const COL_LABELS: [&str; 5] = ["< 100", "100–500", "500–2 000", "2 000–10 000", "> 10 000"];

fn lima_offset() -> FixedOffset {
    FixedOffset::west_opt(5 * 3600).unwrap()
}

pub fn duration_bucket(hours: f64) -> usize {
    if hours < 4.0 {
        0
    } else if hours < 8.0 {
        1
    } else if hours < 24.0 {
        2
    } else if hours < 72.0 {
        3
    } else {
        4
    }
}

pub fn connections_bucket(conn: f64) -> usize {
    if conn < 100.0 {
        0
    } else if conn < 500.0 {
        1
    } else if conn < 2000.0 {
        2
    } else if conn < 10000.0 {
        3
    } else {
        4
    }
}

fn parse_cell(raw: Option<&str>) -> Result<Option<(usize, usize)>, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    let parts: Vec<&str> = s.split(',').map(str::trim).collect();
    if parts.len() != 2 {
        return Err("cell debe tener formato fila,columna (ej. 4,4).".to_string());
    }
    let r = parts[0]
        .parse::<isize>()
        .map_err(|_| "cell debe tener formato fila,columna (ej. 4,4).".to_string())?;
    let c = parts[1]
        .parse::<isize>()
        .map_err(|_| "cell debe tener formato fila,columna (ej. 4,4).".to_string())?;
    if !(0..=4).contains(&r) || !(0..=4).contains(&c) {
        return Err("cell fuera de rango (0..4, 0..4).".to_string());
    }
    Ok(Some((r as usize, c as usize)))
}

pub fn normalize_nivel_filter(raw: Option<&str>) -> Result<String, String> {
    let norm = raw.unwrap_or("").trim().to_ascii_lowercase();
    if norm.is_empty() {
        return Ok(String::new());
    }
    let mapped = match norm.as_str() {
        "t2-n1" => "n1",
        "t2-n1_5" | "t2-n1.5" | "t2-n15" | "n1.5" => "n1_5",
        "t2-n2" => "n2",
        "dept" | "departamento" => "region",
        other => other,
    };
    if matches!(
        mapped,
        "n1" | "n1_5" | "n2" | "region" | "macro" | "nacional"
    ) {
        Ok(mapped.to_string())
    } else {
        Err("nivel debe ser uno de: n1, n1_5, n2, region, macro, nacional.".to_string())
    }
}

fn parse_iso_date_default(raw: Option<&str>, default: NaiveDate) -> Result<NaiveDate, String> {
    let Some(s) = raw.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(default);
    };
    let prefix: String = s.chars().take(10).collect();
    NaiveDate::parse_from_str(&prefix, "%Y-%m-%d")
        .map_err(|_| format!("Fecha inválida: '{s}'."))
}

fn req_first<'a>(params: &'a HashMap<String, Vec<String>>, key: &str) -> Option<&'a str> {
    params
        .get(key)
        .and_then(|v| v.first())
        .map(String::as_str)
}

async fn latest_load_meta(pool: &PgPool) -> Value {
    let row = sqlx::query(
        "SELECT started_at, finished_at, status, summary
         FROM catalog_interrupcioncarga
         WHERE status = 'OK'
         ORDER BY started_at DESC
         LIMIT 1",
    )
    .fetch_optional(pool)
    .await
    .ok()
    .flatten();

    let Some(r) = row else {
        return Value::Null;
    };
    let started: Option<DateTime<Utc>> = r.try_get("started_at").ok();
    let finished: Option<DateTime<Utc>> = r.try_get("finished_at").ok().flatten();
    let status: String = r.try_get("status").unwrap_or_default();
    let summary: Value = r.try_get("summary").unwrap_or_else(|_| json!({}));

    json!({
        "started_at": started.map(|d| d.with_timezone(&lima_offset()).to_rfc3339()),
        "finished_at": finished.map(|d| d.with_timezone(&lima_offset()).to_rfc3339()),
        "status": status,
        "summary": summary,
    })
}

pub async fn interrupciones_matriz(
    State(state): State<AppState>,
    headers: HeaderMap,
    uri: axum::http::Uri,
) -> Response {
    let params = get_query_params(uri.query());
    let today = Utc::now().with_timezone(&lima_offset()).date_naive();
    let default_desde = NaiveDate::from_ymd_opt(2024, 1, 1).unwrap();
    let default_hasta = NaiveDate::from_ymd_opt(today.year().max(2026), 12, 31).unwrap();

    let desde = match parse_iso_date_default(req_first(&params, "desde"), default_desde) {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let hasta = match parse_iso_date_default(req_first(&params, "hasta"), default_hasta) {
        Ok(d) => d,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let selected_cell = match parse_cell(req_first(&params, "cell")) {
        Ok(c) => c,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let mut nivel = match normalize_nivel_filter(req_first(&params, "nivel")) {
        Ok(n) => n,
        Err(msg) => return json_error(StatusCode::BAD_REQUEST, &msg, None),
    };
    let offset = match req_first(&params, "offset").map(str::trim).filter(|s| !s.is_empty()) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) => v.max(0) as usize,
            Err(_) => return json_error(StatusCode::BAD_REQUEST, "offset debe ser entero.", None),
        },
        None => 0,
    };
    let limit = match req_first(&params, "limit").map(str::trim).filter(|s| !s.is_empty()) {
        Some(s) => match s.parse::<i64>() {
            Ok(v) => v.clamp(1, 200) as usize,
            Err(_) => return json_error(StatusCode::BAD_REQUEST, "limit debe ser entero.", None),
        },
        None => 50,
    };

    let mut node_id = req_first(&params, "node_id")
        .unwrap_or("")
        .trim()
        .to_string();
    if node_id.is_empty() {
        let n2_param = req_first(&params, "n2").unwrap_or("").trim();
        let n1_5_param = req_first(&params, "n1_5").unwrap_or("").trim();
        let n1_param = req_first(&params, "n1").unwrap_or("").trim();
        if !n2_param.is_empty() {
            node_id = n2_param.to_string();
            if nivel.is_empty() {
                nivel = "n2".to_string();
            }
        } else if !n1_5_param.is_empty() {
            node_id = n1_5_param.to_string();
            if nivel.is_empty() {
                nivel = "n1_5".to_string();
            }
        } else if !n1_param.is_empty() {
            node_id = n1_param.to_string();
            if nivel.is_empty() {
                nivel = "n1".to_string();
            }
        }
    }
    if matches!(nivel.as_str(), "n1" | "n1_5" | "n2") && node_id.is_empty() {
        return json_error(
            StatusCode::BAD_REQUEST,
            &format!("node_id es requerido cuando nivel='{nivel}'."),
            None,
        );
    }
    if !node_id.is_empty() && nivel.is_empty() {
        nivel = if node_id.matches('.').count() >= 2 {
            "n2".to_string()
        } else if node_id.contains('.') {
            "n1_5".to_string()
        } else {
            "n1".to_string()
        };
    }

    // If nivel == "n2", resolve its N1.5 parent from catalog_t2geometry for SectorConciliacion matching
    let resolved_n1_5_for_n2: Option<String> = if nivel == "n2" && !node_id.is_empty() {
        sqlx::query_scalar::<_, String>(
            "SELECT parent_node_id FROM catalog_t2geometry WHERE level = 't2-n2' AND node_id = $1 AND active = TRUE LIMIT 1",
        )
        .bind(&node_id)
        .fetch_optional(&state.pool)
        .await
        .ok()
        .flatten()
    } else {
        None
    };

    let base = req_first(&params, "base")
        .unwrap_or("saneada")
        .trim()
        .to_ascii_lowercase();
    if base != "saneada" && base != "cruda" {
        return json_error(
            StatusCode::BAD_REQUEST,
            "base debe ser 'saneada' o 'cruda'.",
            None,
        );
    }

    let raw_estados = req_first(&params, "estados")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("vigente,abierto_antiguo,cerrado");
    let mut estados_set: HashSet<&'static str> = HashSet::new();
    for k in raw_estados.split(',') {
        match k.trim().to_ascii_lowercase().as_str() {
            "vigente" | "activo_vigente" => {
                estados_set.insert("activo_vigente");
            }
            "abierto_antiguo" => {
                estados_set.insert("abierto_antiguo");
            }
            "cerrado" => {
                estados_set.insert("cerrado");
            }
            "programado" | "programado_futuro" => {
                estados_set.insert("programado_futuro");
            }
            _ => {}
        }
    }
    if estados_set.is_empty() && raw_estados != "none" {
        estados_set.insert("activo_vigente");
        estados_set.insert("abierto_antiguo");
        estados_set.insert("cerrado");
    }

    let raw_tipos = req_first(&params, "tipos")
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("programado,no_programado");
    let mut tipos_set: HashSet<&'static str> = HashSet::new();
    for k in raw_tipos.split(',') {
        match k.trim().to_ascii_lowercase().as_str() {
            "programado" | "programada" => {
                tipos_set.insert("PROGRAMADA");
            }
            "no_programado" | "imprevista" => {
                tipos_set.insert("IMPREVISTA");
            }
            _ => {}
        }
    }
    if tipos_set.is_empty() && raw_tipos != "none" {
        tipos_set.insert("PROGRAMADA");
        tipos_set.insert("IMPREVISTA");
    }

    let raw_macro = req_first(&params, "macro").unwrap_or("").trim();
    let macro_filter: String = if raw_macro.is_empty() {
        String::new()
    } else {
        MACROS_ORDER
            .iter()
            .find(|&&m| m.eq_ignore_ascii_case(raw_macro))
            .map(|&m| m.to_string())
            .unwrap_or_default()
    };

    let dept_filter = normalize_dept_filter(
        req_first(&params, "departamento")
            .or_else(|| req_first(&params, "dep"))
            .unwrap_or(""),
    );

    let lima = lima_offset();
    let dt_start = lima
        .from_local_datetime(&desde.and_time(NaiveTime::MIN))
        .unwrap()
        .with_timezone(&Utc);
    let dt_end = lima
        .from_local_datetime(
            &(hasta.succ_opt().unwrap_or(hasta)).and_time(NaiveTime::MIN),
        )
        .unwrap()
        .with_timezone(&Utc);

    let sql_events = "SELECT
            e.objectid,
            e.departamento,
            e.provincia,
            e.distrito,
            e.eps_normalizada,
            e.eps_raw,
            e.sector_nombre,
            e.motivo_raw,
            e.tipo,
            e.fecha_inicio,
            e.fecha_fin_estimada,
            e.conexiones_afectadas::float8,
            e.duracion_horas,
            s.vigencia,
            s.conexiones_saneadas::float8,
            s.duracion_saneada_h,
            c.estado,
            c.n1_node_id,
            c.n1_5_node_id
        FROM catalog_interrupcionservicio e
        LEFT JOIN catalog_interrupcionimpactosaneado s ON s.evento_id = e.id
        LEFT JOIN catalog_sectorconciliacion c ON c.sector_id = e.sector_id
        WHERE e.fecha_inicio >= $1 AND e.fecha_inicio < $2";

    let sql_years = "SELECT DISTINCT EXTRACT(YEAR FROM fecha_inicio)::int
        FROM catalog_interrupcionservicio
        WHERE fecha_inicio IS NOT NULL
        ORDER BY 1";

    let (rows_res, years_res, last_load) = tokio::join!(
        sqlx::query(sql_events)
            .bind(dt_start)
            .bind(dt_end)
            .fetch_all(&state.pool),
        sqlx::query_scalar::<_, i32>(sql_years).fetch_all(&state.pool),
        latest_load_meta(&state.pool),
    );

    let rows = match rows_res {
        Ok(r) => r,
        Err(e) => {
            return json_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                &format!("Error consultando interrupciones: {e}"),
                None,
            )
        }
    };
    let rows_nonempty = !rows.is_empty();
    let years_all = years_res.unwrap_or_default();

    let mut matrix = [[0i64; 5]; 5];
    #[derive(Default, Clone)]
    struct Bucket {
        bajo: i64,
        medio: i64,
        alto: i64,
        critico: i64,
        sin: i64,
        tot: i64,
    }
    impl Bucket {
        fn add_sev(&mut self, sev: &str) {
            match sev {
                "Bajo" => self.bajo += 1,
                "Medio" => self.medio += 1,
                "Alto" => self.alto += 1,
                "Critico" => self.critico += 1,
                _ => self.sin += 1,
            }
            self.tot += 1;
        }
        fn add_sin(&mut self) {
            self.sin += 1;
            self.tot += 1;
        }
    }

    let mut tot = Bucket::default();
    let mut by_macro: HashMap<&str, Bucket> =
        MACROS_ORDER.iter().map(|&m| (m, Bucket::default())).collect();
    let mut departments_seen: BTreeSet<String> = BTreeSet::new();
    let mut years_seen: BTreeSet<i32> = BTreeSet::new();
    let mut cell_events: Vec<(f64, Value)> = Vec::new();
    let mut unassigned_dept_events: i64 = 0;

    for r in rows {
        let objectid: i64 = r.try_get("objectid").unwrap_or(0);
        let dept_raw: Option<String> = r.try_get("departamento").ok().flatten();
        let prov_raw: Option<String> = r.try_get("provincia").ok().flatten();
        let distrito: Option<String> = r.try_get("distrito").ok().flatten();
        let eps_norm: Option<String> = r.try_get("eps_normalizada").ok().flatten();
        let eps_raw: Option<String> = r.try_get("eps_raw").ok().flatten();
        let sector_nombre: Option<String> = r.try_get("sector_nombre").ok().flatten();
        let motivo_raw: Option<String> = r.try_get("motivo_raw").ok().flatten();
        let tipo: Option<String> = r.try_get("tipo").ok().flatten();
        let fecha_inicio: Option<DateTime<Utc>> = r.try_get("fecha_inicio").ok().flatten();
        let fecha_fin: Option<DateTime<Utc>> = r.try_get("fecha_fin_estimada").ok().flatten();
        let conn_cruda: Option<f64> = r.try_get(11).ok().flatten();
        let dur_cruda: Option<f64> = r.try_get("duracion_horas").ok().flatten();
        let vigencia: Option<String> = r.try_get("vigencia").ok().flatten();
        let conn_san: Option<f64> = r.try_get(14).ok().flatten();
        let dur_san: Option<f64> = r.try_get("duracion_saneada_h").ok().flatten();
        let conc_estado: Option<String> = r.try_get("estado").ok().flatten();
        let conc_n1: Option<String> = r.try_get("n1_node_id").ok().flatten();
        let conc_n1_5: Option<String> = r.try_get("n1_5_node_id").ok().flatten();

        let norm_dept = normalize(dept_raw.as_deref().unwrap_or(""));
        let canon_reg = canonical_region(dept_raw.as_deref(), prov_raw.as_deref());
        if !canon_reg.is_empty() {
            departments_seen.insert(canon_reg.clone());
        }
        if let Some(fi) = fecha_inicio {
            years_seen.insert(fi.with_timezone(&lima).year());
        }

        let vig = vigencia.unwrap_or_else(|| "cerrado".to_string());
        if raw_estados == "none" || !estados_set.contains(vig.as_str()) {
            continue;
        }
        let tipo_eff = tipo.unwrap_or_else(|| "IMPREVISTA".to_string());
        if raw_tipos == "none" || !tipos_set.contains(tipo_eff.as_str()) {
            continue;
        }

        if !dept_filter.is_empty() {
            if dept_filter == "LIMA" {
                if norm_dept != "LIMA" {
                    continue;
                }
            } else if canon_reg != dept_filter {
                continue;
            }
        }

        let is_assigned = conc_estado.as_deref() == Some("asignado");
        if !is_assigned {
            unassigned_dept_events += 1;
        }

        if nivel == "n1" {
            if !is_assigned || conc_n1.as_deref() != Some(node_id.as_str()) {
                continue;
            }
        } else if nivel == "n1_5" {
            if !is_assigned || conc_n1_5.as_deref() != Some(node_id.as_str()) {
                continue;
            }
        } else if nivel == "n2" {
            let target_n15 = resolved_n1_5_for_n2.as_deref().unwrap_or(node_id.as_str());
            if !is_assigned || conc_n1_5.as_deref() != Some(target_n15) {
                continue;
            }
        }

        let macro_opt = macro_for_canonical_region(&canon_reg);
        let in_macro = macro_filter.is_empty() || macro_opt == Some(macro_filter.as_str());

        let (conn_val, dur_val) = if base == "cruda" {
            (conn_cruda, dur_cruda)
        } else {
            (conn_san, dur_san)
        };

        match (conn_val, dur_val) {
            (Some(cv), Some(dv)) => {
                let ri = duration_bucket(dv);
                let ci = connections_bucket(cv);
                let sev = SEV_GRID[ri][ci];
                if let Some(m) = macro_opt {
                    if let Some(b) = by_macro.get_mut(m) {
                        b.add_sev(sev);
                    }
                }
                if in_macro {
                    matrix[ri][ci] += 1;
                    tot.add_sev(sev);
                    if selected_cell == Some((ri, ci)) {
                        let ch = cv * dv;
                        let eps_disp = eps_norm
                            .filter(|s| !s.is_empty())
                            .or_else(|| eps_raw.filter(|s| !s.is_empty()))
                            .unwrap_or_else(|| "Sin EPS".to_string());
                        let dash = |o: Option<String>| {
                            o.filter(|s| !s.is_empty()).unwrap_or_else(|| "—".to_string())
                        };
                        cell_events.push((
                            ch,
                            json!({
                                "id": objectid,
                                "inicio": fecha_inicio.map(|dt| dt.with_timezone(&lima).format("%Y-%m-%d %H:%M").to_string()),
                                "fin_estimado": fecha_fin.map(|dt| dt.with_timezone(&lima).format("%Y-%m-%d %H:%M").to_string()),
                                "vigencia": vig,
                                "tipo": tipo_eff,
                                "eps": eps_disp,
                                "sector": dash(sector_nombre),
                                "distrito": dash(distrito),
                                "departamento": if norm_dept.is_empty() { "—".to_string() } else { norm_dept },
                                "motivo": dash(motivo_raw),
                                "conexiones": cv as i64,
                                "horas": round2(dv),
                                "conexiones_hora": ch.round() as i64,
                            }),
                        ));
                    }
                }
            }
            _ => {
                if let Some(m) = macro_opt {
                    if let Some(b) = by_macro.get_mut(m) {
                        b.add_sin();
                    }
                }
                if in_macro {
                    tot.add_sin();
                }
            }
        }
    }

    let classified = tot.tot - tot.sin;
    let detail_payload = selected_cell.map(|(r_sel, c_sel)| {
        cell_events.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
        let total_ev = cell_events.len();
        let sliced: Vec<Value> = cell_events
            .into_iter()
            .skip(offset)
            .take(limit)
            .map(|(_, v)| v)
            .collect();
        json!({
            "row": r_sel,
            "col": c_sel,
            "row_label": ROW_LABELS[r_sel],
            "col_label": COL_LABELS[c_sel],
            "severity": SEV_GRID[r_sel][c_sel],
            "total": total_ev,
            "offset": offset,
            "limit": limit,
            "events": sliced,
        })
    });

    let macro_rows: Vec<Value> = MACROS_ORDER
        .iter()
        .map(|&m| {
            let b = &by_macro[m];
            json!({
                "macro": m,
                "Bajo": b.bajo,
                "Medio": b.medio,
                "Alto": b.alto,
                "Critico": b.critico,
                "sin": b.sin,
                "tot": b.tot,
            })
        })
        .collect();

    let macro_total = json!({
        "macro": "Total",
        "Bajo": MACROS_ORDER.iter().map(|m| by_macro[m].bajo).sum::<i64>(),
        "Medio": MACROS_ORDER.iter().map(|m| by_macro[m].medio).sum::<i64>(),
        "Alto": MACROS_ORDER.iter().map(|m| by_macro[m].alto).sum::<i64>(),
        "Critico": MACROS_ORDER.iter().map(|m| by_macro[m].critico).sum::<i64>(),
        "sin": MACROS_ORDER.iter().map(|m| by_macro[m].sin).sum::<i64>(),
        "tot": MACROS_ORDER.iter().map(|m| by_macro[m].tot).sum::<i64>(),
    });

    let departments_list: Vec<Value> = departments_seen
        .iter()
        .filter_map(|d| {
            let m = macro_for_canonical_region(d).unwrap_or("");
            if !macro_filter.is_empty() && m != macro_filter {
                return None;
            }
            Some(json!({
                "code": d,
                "label": title_case(d),
                "macro": m,
            }))
        })
        .collect();

    let effective_nivel = if matches!(nivel.as_str(), "n1" | "n1_5" | "n2") {
        nivel.as_str()
    } else if !dept_filter.is_empty() {
        "region"
    } else if !macro_filter.is_empty() {
        "macro"
    } else {
        "nacional"
    };
    let matching_mode = if matches!(effective_nivel, "n1" | "n1_5" | "n2") {
        "geoespacial_t2"
    } else {
        "territorial_texto"
    };

    let years: Vec<i32> = if !years_all.is_empty() {
        years_all
    } else if !years_seen.is_empty() {
        years_seen.into_iter().collect()
    } else {
        vec![2024, 2025, 2026]
    };

    let atribucion_nivel = if effective_nivel == "n2" {
        Some("n1_5_heredada")
    } else {
        None
    };

    let mut payload = Map::new();
    payload.insert("type".to_string(), json!("InterrupcionesMatrizGravedad"));
    payload.insert("available".to_string(), json!(tot.tot > 0 || rows_nonempty));
    payload.insert("base".to_string(), json!(base));
    if let Some(attr) = atribucion_nivel {
        payload.insert("atribucion_nivel".to_string(), json!(attr));
    }
    payload.insert(
        "filters".to_string(),
        json!({
            "desde": desde.format("%Y-%m-%d").to_string(),
            "hasta": hasta.format("%Y-%m-%d").to_string(),
            "nivel": effective_nivel,
            "node_id": if node_id.is_empty() { Value::Null } else { json!(node_id) },
            "macro": if macro_filter.is_empty() { Value::Null } else { json!(macro_filter) },
            "departamento": if dept_filter.is_empty() { Value::Null } else { json!(dept_filter) },
        }),
    );
    let mut scope_meta = json!({
        "nivel": effective_nivel,
        "node_id": if node_id.is_empty() { Value::Null } else { json!(node_id) },
        "matching_mode": matching_mode,
        "unassigned_dept_events": if dept_filter.is_empty() { Value::Null } else { json!(unassigned_dept_events) },
    });
    if let Some(attr) = atribucion_nivel {
        if let Some(obj) = scope_meta.as_object_mut() {
            obj.insert("atribucion_nivel".to_string(), json!(attr));
        }
    }
    payload.insert("scope_meta".to_string(), scope_meta);
    payload.insert("row_labels".to_string(), json!(ROW_LABELS));
    payload.insert("col_labels".to_string(), json!(COL_LABELS));
    payload.insert("sev_grid".to_string(), json!(SEV_GRID));
    payload.insert("matrix".to_string(), json!(matrix));
    payload.insert(
        "tiles".to_string(),
        json!({
            "Bajo": tot.bajo,
            "Medio": tot.medio,
            "Alto": tot.alto,
            "Critico": tot.critico,
            "sin": tot.sin,
            "tot": tot.tot,
            "clasificados": classified,
        }),
    );
    payload.insert("by_macro".to_string(), Value::Array(macro_rows));
    payload.insert("by_macro_total".to_string(), macro_total);
    payload.insert("departments".to_string(), Value::Array(departments_list));
    payload.insert("years".to_string(), json!(years));
    payload.insert("detail".to_string(), detail_payload.unwrap_or(Value::Null));
    payload.insert("last_load".to_string(), last_load);

    json_response(
        &headers,
        &Value::Object(payload),
        "application/json; charset=utf-8",
    )
}
