use crate::common::{
    inversiones_nodo_data, normalize, region_unit_aliases, round2, t2_postgis_enabled,
};
use crate::t2::{n2_by_n1_5, t2_ccpp_assignment_where};
use serde_json::{json, Map, Value};
use sqlx::{PgPool, Row};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};
use tokio::sync::RwLock;

static FIN_MAP_CACHE: OnceLock<RwLock<Option<(Instant, Arc<HashMap<String, ProjectInfo>>)>>> =
    OnceLock::new();
const FIN_MAP_TTL_SECS: u64 = 1800;

#[derive(Clone, Debug)]
pub struct ProjectInfo {
    pub cui: String,
    pub nombre: String,
    pub entidad: String,
    pub formulador: String,
    pub monitorea: String,
    pub tipo: String,
    pub estado: String,
    pub grupo: String,
    pub orden: i64,
    pub n_nodos: i64,
    pub funcion: String,
    pub costo_actualizado: Option<f64>,
    pub presupuesto_ejecutado: Option<f64>,
    pub presupuesto_planificado: Option<f64>,
    pub avance_pct: Option<f64>,
    pub beneficiarios: Option<i64>,
}

impl ProjectInfo {
    fn from_json(cui: &str, v: &Value) -> Self {
        let obj = v.as_object();
        let get_str = |k: &str| {
            obj.and_then(|o| o.get(k))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string()
        };
        let get_f64 = |k: &str| obj.and_then(|o| o.get(k)).and_then(to_f64_opt);
        let estado = {
            let e = get_str("estado");
            if e.is_empty() {
                "ACTIVO".to_string()
            } else {
                e
            }
        };
        let grupo = {
            let g = get_str("grupo");
            if !g.is_empty() {
                g
            } else if matches!(estado.to_uppercase().as_str(), "CERRADO" | "DESACTIVADO") {
                "cerrado".to_string()
            } else {
                "activo".to_string()
            }
        };
        Self {
            cui: cui.to_string(),
            nombre: get_str("nombre"),
            entidad: get_str("entidad"),
            formulador: {
                let f = get_str("formulador");
                if f.is_empty() {
                    get_str("entidad")
                } else {
                    f
                }
            },
            monitorea: get_str("monitorea"),
            tipo: {
                let t = get_str("tipo");
                if t.is_empty() {
                    "PROYECTO".to_string()
                } else {
                    t
                }
            },
            estado,
            grupo,
            orden: obj
                .and_then(|o| o.get("orden"))
                .and_then(|x| x.as_i64())
                .unwrap_or(100_000_000),
            n_nodos: obj
                .and_then(|o| o.get("n_nodos"))
                .and_then(|x| x.as_i64())
                .unwrap_or(1),
            funcion: get_str("funcion"),
            costo_actualizado: get_f64("costo_actualizado"),
            presupuesto_ejecutado: get_f64("presupuesto_ejecutado"),
            presupuesto_planificado: get_f64("presupuesto_planificado"),
            avance_pct: get_f64("avance_pct"),
            beneficiarios: obj
                .and_then(|o| o.get("beneficiarios"))
                .and_then(|x| x.as_i64().or_else(|| x.as_f64().map(|f| f.round() as i64))),
        }
    }
}

pub fn to_f64_opt(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::String(s) if !s.trim().is_empty() => s.trim().parse::<f64>().ok(),
        _ => None,
    }
}

pub fn parse_str_f64(s: Option<String>) -> Option<f64> {
    s.and_then(|v| {
        let t = v.trim();
        if t.is_empty() {
            None
        } else {
            t.parse::<f64>().ok()
        }
    })
}

fn via_rank(via: &str) -> u8 {
    match via {
        "coordenada" => 0,
        "ccpp" => 1,
        "distrito" => 2,
        _ => 99,
    }
}

pub fn deduplicate_investment_entries(entries: &[(String, String)]) -> Vec<(String, String)> {
    let mut best: HashMap<String, String> = HashMap::new();
    let mut order: Vec<String> = Vec::new();
    for (cui, via) in entries {
        if cui.is_empty() {
            continue;
        }
        if let Some(existing) = best.get_mut(cui) {
            if via_rank(via) < via_rank(existing) {
                *existing = via.clone();
            }
        } else {
            order.push(cui.clone());
            best.insert(cui.clone(), via.clone());
        }
    }
    order
        .into_iter()
        .filter_map(|c| best.remove(&c).map(|v| (c, v)))
        .collect()
}

pub async fn entradas_inversiones(
    pool: &PgPool,
    data: &Value,
    nivel: &str,
    id_entidad: &str,
) -> Option<Vec<(String, String)>> {
    let por_nodo = data.get("por_nodo").and_then(|v| v.as_object())?;
    let proyectos = data.get("proyectos").and_then(|v| v.as_object());
    let parse_entries = |arr: &[Value]| -> Vec<(String, String)> {
        arr.iter()
            .filter_map(|e| {
                let a = e.as_array()?;
                let cui = a.first()?.as_str()?.to_string();
                let via = a.get(1)?.as_str()?.to_string();
                Some((cui, via))
            })
            .collect()
    };

    if nivel == "t2-n1" || nivel == "t2-n2" {
        let entries = por_nodo.get(id_entidad)?.as_array()?;
        return Some(deduplicate_investment_entries(&parse_entries(entries)));
    }
    if nivel == "t2-n1_5" {
        let n2_map = n2_by_n1_5(pool).await;
        let n2_list = n2_map.get(id_entidad)?;
        let mut entries = Vec::new();
        for n2_id in n2_list {
            if let Some(arr) = por_nodo.get(n2_id).and_then(|v| v.as_array()) {
                entries.extend(parse_entries(arr));
            }
        }
        return Some(deduplicate_investment_entries(&entries));
    }

    let clave: String = normalize(id_entidad)
        .chars()
        .map(|c| if c.is_whitespace() || c == '-' { '_' } else { c })
        .collect();
    let jerarquia = data.get("jerarquia").and_then(|v| v.as_object())?;
    let mut n1s: Vec<String> = Vec::new();
    if nivel == "nacional" || nivel == "pais" {
        for regiones in jerarquia.values() {
            if let Some(rmap) = regiones.as_object() {
                for region in rmap.values() {
                    if let Some(arr) = region.as_array() {
                        for n1 in arr {
                            if let Some(s) = n1.as_str() {
                                n1s.push(s.to_string());
                            }
                        }
                    }
                }
            }
        }
    } else if nivel == "macro" || nivel == "macros" {
        if let Some(rmap) = jerarquia.get(&clave).and_then(|v| v.as_object()) {
            for region in rmap.values() {
                if let Some(arr) = region.as_array() {
                    for n1 in arr {
                        if let Some(s) = n1.as_str() {
                            n1s.push(s.to_string());
                        }
                    }
                }
            }
        }
    } else {
        let region_keys: Vec<String> = region_unit_aliases()
            .get(clave.as_str())
            .map(|v| v.iter().map(|s| s.to_string()).collect())
            .unwrap_or_else(|| vec![clave.clone()]);
        for regiones in jerarquia.values() {
            if let Some(rmap) = regiones.as_object() {
                for rk in &region_keys {
                    if let Some(arr) = rmap.get(rk).and_then(|v| v.as_array()) {
                        for n1 in arr {
                            if let Some(s) = n1.as_str() {
                                n1s.push(s.to_string());
                            }
                        }
                    }
                }
            }
        }
    }

    if n1s.is_empty() {
        return None;
    }

    let mut mejor: HashMap<String, String> = HashMap::new();
    for n1 in n1s {
        if let Some(arr) = por_nodo.get(&n1).and_then(|v| v.as_array()) {
            for (cui, via) in parse_entries(arr) {
                if let Some(prev) = mejor.get_mut(&cui) {
                    if via_rank(&via) < via_rank(prev) {
                        *prev = via;
                    }
                } else {
                    mejor.insert(cui, via);
                }
            }
        }
    }

    let mut out: Vec<(String, String)> = mejor.into_iter().collect();
    out.sort_by(|a, b| {
        let pa = proyectos.and_then(|p| p.get(&a.0));
        let pb = proyectos.and_then(|p| p.get(&b.0));
        let ga = pa
            .and_then(|x| x.get("grupo"))
            .and_then(|x| x.as_str())
            .unwrap_or("")
            != "activo";
        let gb = pb
            .and_then(|x| x.get("grupo"))
            .and_then(|x| x.as_str())
            .unwrap_or("")
            != "activo";
        let oa = pa
            .and_then(|x| x.get("orden"))
            .and_then(|x| x.as_i64())
            .unwrap_or(1_000_000_000);
        let ob = pb
            .and_then(|x| x.get("orden"))
            .and_then(|x| x.as_i64())
            .unwrap_or(1_000_000_000);
        ga.cmp(&gb).then_with(|| oa.cmp(&ob))
    });
    Some(out)
}

pub async fn fetch_projects_financial_by_cuis(
    pool: &PgPool,
    cuis: &[String],
) -> HashMap<String, ProjectInfo> {
    if cuis.is_empty() {
        return HashMap::new();
    }
    let sql = "SELECT
            codigo_inversion,
            nombre,
            entidad,
            sector,
            tipo_intervencion,
            estado,
            funcion,
            costo_actualizado::float8,
            presupuesto_ejecutado::float8,
            presupuesto_planificado::float8,
            avance_ejecucion::float8,
            raw_payload->>'DEVEN_ACUMUL_ANIO_ANT' AS dev_ant,
            raw_payload->>'DEV_ANIO_ACTUAL' AS dev_act,
            raw_payload->>'DEVENGUE' AS devengue,
            raw_payload->>'DEV_ANUAL' AS dev_anual,
            raw_payload->>'PIM_ANIO_ACTUAL' AS pim_act,
            raw_payload->>'PIM_ANUAL' AS pim_anual,
            raw_payload->>'PIM_TOTAL' AS pim_tot,
            raw_payload->>'TIPO_INVERSION' AS tipo_raw,
            raw_payload->>'AVANCE_EJECUCION' AS avance_raw,
            raw_payload->>'COSTO_ACTUALIZADO' AS costo_raw,
            raw_payload->>'NUM_HABITANTES_BENEF' AS benef_raw
        FROM core_investmentproject
        WHERE codigo_inversion = ANY($1)";

    let Ok(rows) = sqlx::query(sql).bind(cuis).fetch_all(pool).await else {
        return HashMap::new();
    };
    rows_to_project_map(rows)
}

async fn postgis_projects_financial_map(pool: &PgPool) -> Arc<HashMap<String, ProjectInfo>> {
    let cache = FIN_MAP_CACHE.get_or_init(|| RwLock::new(None));
    {
        let guard = cache.read().await;
        if let Some((ts, ref map)) = *guard {
            if ts.elapsed() < Duration::from_secs(FIN_MAP_TTL_SECS) {
                return Arc::clone(map);
            }
        }
    }

    let sql = "SELECT
            codigo_inversion,
            nombre,
            entidad,
            sector,
            tipo_intervencion,
            estado,
            funcion,
            costo_actualizado::float8,
            presupuesto_ejecutado::float8,
            presupuesto_planificado::float8,
            avance_ejecucion::float8
        FROM core_investmentproject";

    let Ok(rows) = sqlx::query(sql).fetch_all(pool).await else {
        return Arc::new(HashMap::new());
    };

    let mut fin_map = HashMap::with_capacity(rows.len());
    for r in rows {
        let cui: String = r.try_get("codigo_inversion").unwrap_or_default();
        if cui.is_empty() {
            continue;
        }
        let nombre: String = r.try_get("nombre").unwrap_or_default();
        let entidad: String = r.try_get("entidad").unwrap_or_default();
        let sector: String = r.try_get("sector").unwrap_or_default();
        let tipo_int: String = r.try_get("tipo_intervencion").unwrap_or_default();
        let estado_raw: String = r.try_get("estado").unwrap_or_default();
        let funcion: String = r.try_get("funcion").unwrap_or_default();
        let costo_col: Option<f64> = r.try_get(7).ok().flatten();
        let ejec_col: Option<f64> = r.try_get(8).ok().flatten();
        let pim_col: Option<f64> = r.try_get(9).ok().flatten();
        let avance_col: Option<f64> = r.try_get(10).ok().flatten();

        let estado = if estado_raw.is_empty() {
            "ACTIVO".to_string()
        } else {
            estado_raw
        };
        let grupo = if matches!(estado.to_uppercase().as_str(), "CERRADO" | "DESACTIVADO") {
            "cerrado".to_string()
        } else {
            "activo".to_string()
        };

        fin_map.insert(
            cui.clone(),
            ProjectInfo {
                cui,
                nombre,
                entidad: entidad.clone(),
                formulador: entidad,
                monitorea: sector,
                tipo: if tipo_int.is_empty() {
                    "PROYECTO".to_string()
                } else {
                    tipo_int
                },
                estado,
                grupo,
                orden: 100_000_000,
                n_nodos: 1,
                funcion,
                costo_actualizado: costo_col,
                presupuesto_ejecutado: ejec_col,
                presupuesto_planificado: pim_col,
                avance_pct: avance_col,
                beneficiarios: None,
            },
        );
    }
    let arc_map = Arc::new(fin_map);
    let mut guard = cache.write().await;
    *guard = Some((Instant::now(), Arc::clone(&arc_map)));
    arc_map
}

fn rows_to_project_map(rows: Vec<sqlx::postgres::PgRow>) -> HashMap<String, ProjectInfo> {
    let mut fin_map = HashMap::with_capacity(rows.len());
    for r in rows {
        let cui: String = r.try_get("codigo_inversion").unwrap_or_default();
        if cui.is_empty() {
            continue;
        }
        let nombre: String = r.try_get("nombre").unwrap_or_default();
        let entidad: String = r.try_get("entidad").unwrap_or_default();
        let sector: String = r.try_get("sector").unwrap_or_default();
        let tipo_int: String = r.try_get("tipo_intervencion").unwrap_or_default();
        let estado_raw: String = r.try_get("estado").unwrap_or_default();
        let funcion: String = r.try_get("funcion").unwrap_or_default();
        let costo_col: Option<f64> = r.try_get(7).ok().flatten();
        let ejec_col: Option<f64> = r.try_get(8).ok().flatten();
        let pim_col: Option<f64> = r.try_get(9).ok().flatten();
        let avance_col: Option<f64> = r.try_get(10).ok().flatten();

        let dev_ant = parse_str_f64(r.try_get("dev_ant").ok().flatten());
        let dev_act = parse_str_f64(r.try_get("dev_act").ok().flatten());
        let devengue = parse_str_f64(r.try_get("devengue").ok().flatten());
        let dev_anual = parse_str_f64(r.try_get("dev_anual").ok().flatten());
        let pim_act = parse_str_f64(r.try_get("pim_act").ok().flatten());
        let pim_anual = parse_str_f64(r.try_get("pim_anual").ok().flatten());
        let pim_tot = parse_str_f64(r.try_get("pim_tot").ok().flatten());
        let tipo_raw: Option<String> = r.try_get("tipo_raw").ok().flatten();
        let avance_raw = parse_str_f64(r.try_get("avance_raw").ok().flatten());
        let costo_raw = parse_str_f64(r.try_get("costo_raw").ok().flatten());
        let benef_raw = parse_str_f64(r.try_get("benef_raw").ok().flatten());

        let costo = costo_col.or(costo_raw);
        let ejec = ejec_col.or_else(|| {
            if dev_ant.is_some() || dev_act.is_some() {
                Some(round2(dev_ant.unwrap_or(0.0) + dev_act.unwrap_or(0.0)))
            } else {
                devengue.or(dev_anual)
            }
        });
        let pim = pim_col.or(pim_act).or(pim_anual).or(pim_tot);
        let avance = avance_col.or(avance_raw);
        let tipo = if !tipo_int.is_empty() {
            tipo_int
        } else {
            tipo_raw.unwrap_or_else(|| "PROYECTO".to_string())
        };
        let estado = if estado_raw.is_empty() {
            "ACTIVO".to_string()
        } else {
            estado_raw
        };
        let grupo = if matches!(estado.to_uppercase().as_str(), "CERRADO" | "DESACTIVADO") {
            "cerrado".to_string()
        } else {
            "activo".to_string()
        };

        fin_map.insert(
            cui.clone(),
            ProjectInfo {
                cui,
                nombre,
                entidad: entidad.clone(),
                formulador: entidad,
                monitorea: sector,
                tipo,
                estado,
                grupo,
                orden: 100_000_000,
                n_nodos: 1,
                funcion,
                costo_actualizado: costo,
                presupuesto_ejecutado: ejec,
                presupuesto_planificado: pim,
                avance_pct: avance,
                beneficiarios: benef_raw.map(|v| v.round() as i64),
            },
        );
    }
    fin_map
}

async fn hydrate_raw_payload_financials(pool: &PgPool, proyectos: &mut HashMap<String, ProjectInfo>) {
    let needing: Vec<String> = proyectos
        .iter()
        .filter(|(_, p)| p.presupuesto_ejecutado.is_none() || p.presupuesto_planificado.is_none())
        .map(|(c, _)| c.clone())
        .collect();
    if needing.is_empty() {
        return;
    }
    let sql = "SELECT
            codigo_inversion,
            raw_payload->>'DEVEN_ACUMUL_ANIO_ANT' AS dev_ant,
            raw_payload->>'DEV_ANIO_ACTUAL' AS dev_act,
            raw_payload->>'DEVENGUE' AS devengue,
            raw_payload->>'DEV_ANUAL' AS dev_anual,
            raw_payload->>'PIM_ANIO_ACTUAL' AS pim_act,
            raw_payload->>'PIM_ANUAL' AS pim_anual,
            raw_payload->>'PIM_TOTAL' AS pim_tot,
            raw_payload->>'TIPO_INVERSION' AS tipo_raw,
            raw_payload->>'AVANCE_EJECUCION' AS avance_raw,
            raw_payload->>'COSTO_ACTUALIZADO' AS costo_raw
        FROM core_investmentproject
        WHERE codigo_inversion = ANY($1)";
    let Ok(rows) = sqlx::query(sql).bind(&needing).fetch_all(pool).await else {
        return;
    };
    for r in rows {
        let cui: String = r.try_get("codigo_inversion").unwrap_or_default();
        let Some(p) = proyectos.get_mut(&cui) else {
            continue;
        };
        if p.presupuesto_ejecutado.is_none() {
            let d_ant = parse_str_f64(r.try_get("dev_ant").ok().flatten());
            let d_act = parse_str_f64(r.try_get("dev_act").ok().flatten());
            if d_ant.is_some() || d_act.is_some() {
                p.presupuesto_ejecutado =
                    Some(round2(d_ant.unwrap_or(0.0) + d_act.unwrap_or(0.0)));
            } else {
                p.presupuesto_ejecutado = parse_str_f64(r.try_get("devengue").ok().flatten())
                    .or_else(|| parse_str_f64(r.try_get("dev_anual").ok().flatten()));
            }
        }
        if p.presupuesto_planificado.is_none() {
            p.presupuesto_planificado = parse_str_f64(r.try_get("pim_act").ok().flatten())
                .or_else(|| parse_str_f64(r.try_get("pim_anual").ok().flatten()))
                .or_else(|| parse_str_f64(r.try_get("pim_tot").ok().flatten()));
        }
        if p.costo_actualizado.is_none() {
            p.costo_actualizado = parse_str_f64(r.try_get("costo_raw").ok().flatten());
        }
        if p.avance_pct.is_none() {
            p.avance_pct = parse_str_f64(r.try_get("avance_raw").ok().flatten());
        }
        if let Ok(Some(tr)) = r.try_get::<Option<String>, _>("tipo_raw") {
            if !tr.is_empty() && (p.tipo.is_empty() || p.tipo == "PROYECTO") {
                p.tipo = tr;
            }
        }
    }
}

pub async fn enrich_inversiones_from_postgis(
    pool: &PgPool,
    nivel: &str,
    id_entidad: &str,
    mut entradas: Vec<(String, String)>,
    proyectos_json: Option<&Map<String, Value>>,
) -> (Vec<(String, String)>, HashMap<String, ProjectInfo>, bool) {
    let clean_nivel = nivel.trim().to_ascii_lowercase();
    let clean_id = id_entidad.trim();

    let mut hydrated: HashMap<String, ProjectInfo> = HashMap::new();
    for (cui, _) in &entradas {
        if let Some(pj) = proyectos_json.and_then(|m| m.get(cui)) {
            hydrated.insert(cui.clone(), ProjectInfo::from_json(cui, pj));
        }
    }

    if !t2_postgis_enabled() {
        let has_ent = !entradas.is_empty();
        return (entradas, hydrated, has_ent);
    }

    let is_national = matches!(clean_nivel.as_str(), "nacional" | "pais");
    let ccpp_where = t2_ccpp_assignment_where(&clean_nivel, clean_id);
    if ccpp_where.is_none() && !is_national {
        hydrate_raw_payload_financials(pool, &mut hydrated).await;
        return (entradas, hydrated, false);
    }

    let mut pcp_cuis: HashSet<String> = HashSet::new();
    let mut v3_cuis: HashSet<String> = HashSet::new();

    if let Some((ref where_sql, ref binds)) = ccpp_where {
        let sql_pcp = format!(
            "SELECT DISTINCT ip.codigo_inversion
             FROM core_projectcentropoblado pcp
             JOIN core_centropoblado cp ON cp.id = pcp.centro_poblado_id
             JOIN core_investmentproject ip ON ip.id = pcp.project_id
             WHERE cp.codigo_inei IN (SELECT a.ccpp_id FROM t2_ccpp_asignacion a WHERE {where_sql})
               AND ip.codigo_inversion IS NOT NULL AND ip.codigo_inversion <> ''"
        );
        let sql_v3 = format!(
            "SELECT DISTINCT v3.cui
             FROM core_projectlink_v3 v3
             WHERE v3.ccpp_codigo IN (SELECT a.ccpp_id FROM t2_ccpp_asignacion a WHERE {where_sql})
               AND v3.nivel IN ('A', 'B')
               AND v3.cui IS NOT NULL AND v3.cui <> ''"
        );
        let mut q1 = sqlx::query_scalar::<_, String>(&sql_pcp);
        let mut q2 = sqlx::query_scalar::<_, String>(&sql_v3);
        for b in binds {
            q1 = q1.bind(b);
            q2 = q2.bind(b);
        }
        let (r1, r2) = tokio::join!(q1.fetch_all(pool), q2.fetch_all(pool));
        if let Ok(list) = r1 {
            pcp_cuis.extend(list);
        }
        if let Ok(list) = r2 {
            v3_cuis.extend(list);
        }
    }

    let fin_map = if is_national {
        postgis_projects_financial_map(pool).await
    } else {
        let mut all_cuis: Vec<String> = pcp_cuis
            .iter()
            .chain(v3_cuis.iter())
            .chain(hydrated.keys())
            .cloned()
            .collect::<HashSet<_>>()
            .into_iter()
            .collect();
        all_cuis.sort();
        Arc::new(fetch_projects_financial_by_cuis(pool, &all_cuis).await)
    };

    for (cui, _) in &entradas {
        if let Some(db_info) = fin_map.get(cui) {
            if let Some(base) = hydrated.get_mut(cui) {
                if base.presupuesto_ejecutado.is_none() {
                    base.presupuesto_ejecutado = db_info.presupuesto_ejecutado;
                }
                if base.presupuesto_planificado.is_none() {
                    base.presupuesto_planificado = db_info.presupuesto_planificado;
                }
                if base.costo_actualizado.is_none() {
                    base.costo_actualizado = db_info.costo_actualizado;
                }
                if base.avance_pct.is_none() {
                    base.avance_pct = db_info.avance_pct;
                }
                if base.funcion.is_empty() {
                    base.funcion = db_info.funcion.clone();
                }
                if base.tipo.is_empty() {
                    base.tipo = db_info.tipo.clone();
                }
                if base.entidad.is_empty() {
                    base.entidad = db_info.entidad.clone();
                }
                if base.beneficiarios.is_none() {
                    base.beneficiarios = db_info.beneficiarios;
                }
            } else {
                hydrated.insert(cui.clone(), db_info.clone());
            }
        }
    }

    let existing_cuis: HashSet<String> = entradas.iter().map(|(c, _)| c.clone()).collect();
    let mut all_postgis_cuis: HashSet<String> = &pcp_cuis | &v3_cuis;
    if is_national {
        all_postgis_cuis.extend(fin_map.keys().cloned());
    }
    let mut missing: Vec<String> = all_postgis_cuis
        .difference(&existing_cuis)
        .cloned()
        .collect();
    missing.sort();

    let mut new_entries = Vec::new();
    for cui in missing {
        if let Some(db_info) = fin_map.get(&cui) {
            hydrated.insert(cui.clone(), db_info.clone());
            let via = if v3_cuis.contains(&cui) {
                "v3"
            } else if pcp_cuis.contains(&cui) {
                "ccpp"
            } else {
                "nacional"
            };
            new_entries.push((cui, via.to_string()));
        }
    }
    if !new_entries.is_empty() {
        new_entries.extend(entradas);
        entradas = new_entries;
    }

    if is_national {
        hydrate_raw_payload_financials(pool, &mut hydrated).await;
    }

    let node_exists = if !entradas.is_empty() {
        true
    } else {
        let mut exists = is_national && !fin_map.is_empty();
        if !exists {
            if let Some((ref where_sql, ref binds)) = ccpp_where {
                let sql_ex = format!(
                    "SELECT EXISTS(SELECT 1 FROM t2_ccpp_asignacion a WHERE {where_sql})"
                );
                let mut q = sqlx::query_scalar::<_, bool>(&sql_ex);
                for b in binds {
                    q = q.bind(b);
                }
                exists = q.fetch_one(pool).await.unwrap_or(false);
            }
        }
        if !exists && matches!(clean_nivel.as_str(), "t2-n1" | "t2-n1_5" | "t2-n2") {
            exists = sqlx::query_scalar::<_, bool>(
                "SELECT EXISTS(SELECT 1 FROM catalog_t2geometry WHERE level = $1 AND node_id = $2 AND active = TRUE)",
            )
            .bind(&clean_nivel)
            .bind(clean_id)
            .fetch_one(pool)
            .await
            .unwrap_or(false);
        }
        exists
    };

    (entradas, hydrated, node_exists)
}

pub struct AggregatedInversiones {
    pub total_proyectos: usize,
    pub total_filtrado: usize,
    pub costo_actualizado_total: Option<f64>,
    pub presupuesto_ejecutado_total: Option<f64>,
    pub pim_total: Option<f64>,
    pub beneficiarios_total: Option<i64>,
    pub brecha_financiera: Option<f64>,
    pub avance_financiero_pct: Option<f64>,
    pub avance_costo_pct: Option<f64>,
    pub avance_ponderado_pct: Option<f64>,
    pub proyectos_con_costo: usize,
    pub multinodo_count: usize,
    pub top5_costo_pct: Option<f64>,
    pub por_tipo: BTreeMap<String, usize>,
    pub por_estado: BTreeMap<String, usize>,
    pub por_funcion: BTreeMap<String, usize>,
    pub por_ubicacion: BTreeMap<String, usize>,
    pub filas: Vec<(String, String, ProjectInfo)>,
}

pub fn compute_filtered_inversiones(
    entradas: &[(String, String)],
    proyectos: &HashMap<String, ProjectInfo>,
    filtro_estado: &str,
    filtro_tipo: &str,
    filtro_funcion: &str,
    filtro_q: &str,
) -> AggregatedInversiones {
    let total_nodo_bruto = entradas.len();
    let mut filas: Vec<(String, String, ProjectInfo)> = Vec::new();

    for (cui, via) in entradas {
        let Some(p) = proyectos.get(cui) else {
            continue;
        };
        if !filtro_estado.is_empty()
            && filtro_estado != p.estado.to_uppercase()
            && filtro_estado != p.grupo.to_uppercase()
        {
            continue;
        }
        if !filtro_tipo.is_empty() && filtro_tipo != p.tipo.to_uppercase() {
            continue;
        }
        if !filtro_funcion.is_empty() && filtro_funcion != p.funcion.to_uppercase() {
            continue;
        }
        if !filtro_q.is_empty() {
            let m_cui = cui.to_lowercase().contains(filtro_q);
            let m_nom = p.nombre.to_lowercase().contains(filtro_q);
            let m_ent = p.entidad.to_lowercase().contains(filtro_q);
            let m_form = p.formulador.to_lowercase().contains(filtro_q);
            if !(m_cui || m_nom || m_ent || m_form) {
                continue;
            }
        }
        filas.push((cui.clone(), via.clone(), p.clone()));
    }

    let mut costo: Vec<f64> = Vec::new();
    let mut ejecutado: Vec<f64> = Vec::new();
    let mut pim: Vec<f64> = Vec::new();
    let mut beneficiarios: Vec<i64> = Vec::new();
    let mut pond_num = 0.0;
    let mut pond_den = 0.0;
    let mut multinodo_count = 0usize;
    let mut por_tipo: BTreeMap<String, usize> = BTreeMap::new();
    let mut por_estado: BTreeMap<String, usize> = BTreeMap::new();
    let mut por_funcion: BTreeMap<String, usize> = BTreeMap::new();
    let mut por_ubicacion: BTreeMap<String, usize> = BTreeMap::new();

    for (_, via, p) in &filas {
        if let Some(c) = p.costo_actualizado {
            costo.push(c);
            if c > 0.0 {
                if let Some(a) = p.avance_pct {
                    if (0.0..=100.0).contains(&a) {
                        pond_num += c * a;
                        pond_den += c;
                    }
                }
            }
        }
        if let Some(e) = p.presupuesto_ejecutado {
            ejecutado.push(e);
        }
        if let Some(pm) = p.presupuesto_planificado {
            pim.push(pm);
        }
        if let Some(b) = p.beneficiarios {
            beneficiarios.push(b);
        }
        if p.n_nodos > 1 {
            multinodo_count += 1;
        }
        *por_tipo
            .entry(if p.tipo.is_empty() {
                "SIN_TIPO".to_string()
            } else {
                p.tipo.clone()
            })
            .or_insert(0) += 1;
        *por_estado
            .entry(if p.estado.is_empty() {
                "SIN_ESTADO".to_string()
            } else {
                p.estado.clone()
            })
            .or_insert(0) += 1;
        *por_funcion
            .entry(if p.funcion.is_empty() {
                "SIN_FUNCION".to_string()
            } else {
                p.funcion.clone()
            })
            .or_insert(0) += 1;
        *por_ubicacion.entry(via.clone()).or_insert(0) += 1;
    }

    let avance = if pond_den > 0.0 {
        Some(round2(pond_num / pond_den))
    } else {
        None
    };
    let costo_total = if costo.is_empty() {
        None
    } else {
        Some(round2(costo.iter().sum()))
    };
    let ejecutado_total = if ejecutado.is_empty() {
        None
    } else {
        Some(round2(ejecutado.iter().sum()))
    };
    let pim_total = if pim.is_empty() {
        None
    } else {
        Some(round2(pim.iter().sum()))
    };
    let brecha_financiera = costo_total.map(|c| round2(c - ejecutado_total.unwrap_or(0.0)));
    let avance_financiero_pct = match (ejecutado_total, pim_total) {
        (Some(e), Some(pm)) if pm > 0.0 => Some(round2((e / pm) * 100.0)),
        _ => None,
    };
    let avance_costo_pct = match (ejecutado_total, costo_total) {
        (Some(e), Some(c)) if c > 0.0 => Some(round2((e / c) * 100.0)),
        _ => None,
    };
    let top5_costo_pct = match costo_total {
        Some(ct) if ct > 0.0 && !costo.is_empty() => {
            let mut sorted = costo.clone();
            sorted.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
            let top5: f64 = sorted.into_iter().take(5).sum();
            Some(round2((top5 / ct) * 100.0))
        }
        _ => None,
    };

    AggregatedInversiones {
        total_proyectos: total_nodo_bruto,
        total_filtrado: filas.len(),
        costo_actualizado_total: costo_total,
        presupuesto_ejecutado_total: ejecutado_total,
        pim_total,
        beneficiarios_total: if beneficiarios.is_empty() {
            None
        } else {
            Some(beneficiarios.iter().sum())
        },
        brecha_financiera,
        avance_financiero_pct,
        avance_costo_pct,
        avance_ponderado_pct: avance,
        proyectos_con_costo: costo.len(),
        multinodo_count,
        top5_costo_pct,
        por_tipo,
        por_estado,
        por_funcion,
        por_ubicacion,
        filas,
    }
}

pub async fn resolve_inversiones_agg(
    pool: &PgPool,
    clean_nivel: &str,
    clean_id: &str,
    filtro_estado: &str,
    filtro_tipo: &str,
    filtro_funcion: &str,
    filtro_q: &str,
) -> Option<AggregatedInversiones> {
    let empty_data = json!({"por_nodo": {}, "proyectos": {}, "jerarquia": {}});
    let data = inversiones_nodo_data().unwrap_or(&empty_data);
    let raw_entradas = entradas_inversiones(pool, data, clean_nivel, clean_id).await;
    let has_raw = raw_entradas.is_some();
    let entradas_list = raw_entradas.unwrap_or_default();
    let proyectos_json = data.get("proyectos").and_then(|v| v.as_object());
    let (entradas_enriched, proyectos_map, node_exists) =
        enrich_inversiones_from_postgis(pool, clean_nivel, clean_id, entradas_list, proyectos_json)
            .await;

    if entradas_enriched.is_empty() && !has_raw && !node_exists {
        return None;
    }
    Some(compute_filtered_inversiones(
        &entradas_enriched,
        &proyectos_map,
        filtro_estado,
        filtro_tipo,
        filtro_funcion,
        filtro_q,
    ))
}

pub fn sort_inversiones_filas(
    filas: &mut [(String, String, ProjectInfo)],
    sort_by: Option<&str>,
    order: Option<&str>,
) {
    let key_name = sort_by.unwrap_or("").trim().to_ascii_lowercase();
    if key_name.is_empty() {
        return;
    }
    let reverse = order.unwrap_or("desc").trim().to_ascii_lowercase() != "asc";

    filas.sort_by(|a, b| {
        let ord = match key_name.as_str() {
            "costo" => {
                let va = a.2.costo_actualizado.unwrap_or(-1.0);
                let vb = b.2.costo_actualizado.unwrap_or(-1.0);
                va.partial_cmp(&vb).unwrap_or(std::cmp::Ordering::Equal)
            }
            "devengado" => {
                let va = a.2.presupuesto_ejecutado.unwrap_or(-1.0);
                let vb = b.2.presupuesto_ejecutado.unwrap_or(-1.0);
                va.partial_cmp(&vb).unwrap_or(std::cmp::Ordering::Equal)
            }
            "pim" => {
                let va = a.2.presupuesto_planificado.unwrap_or(-1.0);
                let vb = b.2.presupuesto_planificado.unwrap_or(-1.0);
                va.partial_cmp(&vb).unwrap_or(std::cmp::Ordering::Equal)
            }
            "brecha" => {
                let va = a
                    .2
                    .costo_actualizado
                    .map(|c| c - a.2.presupuesto_ejecutado.unwrap_or(0.0))
                    .unwrap_or(-1.0);
                let vb = b
                    .2
                    .costo_actualizado
                    .map(|c| c - b.2.presupuesto_ejecutado.unwrap_or(0.0))
                    .unwrap_or(-1.0);
                va.partial_cmp(&vb).unwrap_or(std::cmp::Ordering::Equal)
            }
            "avance" => {
                let av = |p: &ProjectInfo| match (p.costo_actualizado, p.presupuesto_ejecutado) {
                    (Some(c), Some(d)) if c > 0.0 => (d / c) * 100.0,
                    _ => p.avance_pct.unwrap_or(-1.0),
                };
                av(&a.2)
                    .partial_cmp(&av(&b.2))
                    .unwrap_or(std::cmp::Ordering::Equal)
            }
            "nombre" => a.2.nombre.to_lowercase().cmp(&b.2.nombre.to_lowercase()),
            _ => a.0.cmp(&b.0),
        };
        if reverse {
            ord.reverse()
        } else {
            ord
        }
    });
}

pub async fn payload_inversiones_nodo(
    pool: &PgPool,
    nivel: &str,
    id_entidad: &str,
    estado: Option<&str>,
    tipo: Option<&str>,
    limit: usize,
    offset: usize,
    q: Option<&str>,
    funcion: Option<&str>,
    sort_by: Option<&str>,
    order: Option<&str>,
) -> Option<Value> {
    let clean_nivel = nivel.trim().to_ascii_lowercase();
    let clean_id = id_entidad.trim();
    let filtro_estado = estado.unwrap_or("").trim().to_uppercase();
    let filtro_tipo = tipo.unwrap_or("").trim().to_uppercase();
    let filtro_funcion = funcion.unwrap_or("").trim().to_uppercase();
    let filtro_q = q.unwrap_or("").trim().to_lowercase();

    let mut agg_res = resolve_inversiones_agg(
        pool,
        &clean_nivel,
        clean_id,
        &filtro_estado,
        &filtro_tipo,
        &filtro_funcion,
        &filtro_q,
    )
    .await?;

    sort_inversiones_filas(&mut agg_res.filas, sort_by, order);

    let data = inversiones_nodo_data();
    let meta = data.and_then(|d| d.get("meta")).and_then(|m| m.as_object());
    let periodo = meta
        .and_then(|m| m.get("fecha_max_registro"))
        .and_then(|v| v.as_str())
        .map(|f| format!("Fichas registradas hasta {f}"));
    let unidad = meta
        .and_then(|m| m.get("unidad"))
        .cloned()
        .filter(|v| !v.is_null())
        .or_else(|| {
            if clean_nivel == "nacional" || clean_nivel == "pais" {
                Some(json!("Nacional"))
            } else {
                None
            }
        })
        .unwrap_or(Value::Null);
    let fuente = meta
        .and_then(|m| m.get("fuente"))
        .and_then(|v| v.as_str())
        .unwrap_or("MEF / SSI + PostGIS");
    let hash_salida = meta
        .and_then(|m| m.get("hash_salida"))
        .cloned()
        .unwrap_or(Value::Null);
    let particion_version = meta
        .and_then(|m| m.get("particion_version"))
        .cloned()
        .unwrap_or(Value::Null);

    let sliced: Vec<Value> = agg_res
        .filas
        .iter()
        .skip(offset)
        .take(limit)
        .map(|(cui, via, p)| {
            json!({
                "cui": cui,
                "nombre": p.nombre,
                "entidad": p.entidad,
                "formulador": p.formulador,
                "monitorea": p.monitorea,
                "tipo": p.tipo,
                "estado": p.estado,
                "funcion": p.funcion,
                "ubicacion": via,
                "n_nodos": p.n_nodos,
                "costo_actualizado": p.costo_actualizado,
                "presupuesto_ejecutado": p.presupuesto_ejecutado,
                "pim": p.presupuesto_planificado,
                "devengado": p.presupuesto_ejecutado,
                "avance_pct": p.avance_pct,
            })
        })
        .collect();

    Some(json!({
        "nivel": nivel,
        "id": id_entidad,
        "total_proyectos": agg_res.total_proyectos,
        "total_filtrado": agg_res.total_filtrado,
        "costo_actualizado_total": agg_res.costo_actualizado_total,
        "presupuesto_ejecutado_total": agg_res.presupuesto_ejecutado_total,
        "devengado_total": agg_res.presupuesto_ejecutado_total,
        "pim_total": agg_res.pim_total,
        "beneficiarios_total": agg_res.beneficiarios_total,
        "brecha_financiera": agg_res.brecha_financiera,
        "avance_financiero_pct": agg_res.avance_financiero_pct,
        "avance_costo_pct": agg_res.avance_costo_pct,
        "avance_ponderado_pct": agg_res.avance_ponderado_pct,
        "proyectos_con_costo": agg_res.proyectos_con_costo,
        "multinodo_count": agg_res.multinodo_count,
        "top5_costo_pct": agg_res.top5_costo_pct,
        "por_tipo": agg_res.por_tipo,
        "por_estado": agg_res.por_estado,
        "por_funcion": agg_res.por_funcion,
        "por_ubicacion": agg_res.por_ubicacion,
        "periodo": periodo,
        "unidad": unidad,
        "fuente": fuente,
        "hash_salida": hash_salida,
        "particion_version": particion_version,
        "limit": limit,
        "offset": offset,
        "proyectos": sliced,
        "disponible": true,
        "mensaje": "Proyectos de inversión vinculados al nodo mediante PostGIS (T2CcppAssignment + ProjectCentroPoblado / ProjectLinkV3) y matriz de proximidad espacial.",
    }))
}

pub fn build_kpi_inversiones(agg_res: Option<&AggregatedInversiones>, ccpp_total: i64) -> Value {
    let Some(agg) = agg_res else {
        return json!({
            "disponible": false,
            "total_proyectos": null,
            "costo_actualizado_total": null,
            "pim_total": null,
            "devengado_total": null,
            "beneficiarios_total": null,
            "brecha_financiera": null,
            "avance_financiero_pct": null,
            "avance_costo_pct": null,
            "avance_ponderado_pct": null,
            "pim_por_ccpp": null,
            "proyectos_por_100_ccpp": null,
            "por_tipo": {},
            "por_estado": {},
        });
    };
    let costo = agg.costo_actualizado_total;
    let pim = agg.pim_total;
    let dev = agg.presupuesto_ejecutado_total;
    let total_proy = agg.total_proyectos;
    let avance_costo = match (costo, dev) {
        (Some(c), Some(d)) if c > 0.0 => Some(round2((d / c) * 100.0)),
        _ => agg.avance_ponderado_pct,
    };
    let pim_por_ccpp = match pim {
        Some(pm) if ccpp_total > 0 => Some(round2(pm / ccpp_total as f64)),
        _ => None,
    };
    let proyectos_por_100_ccpp = if ccpp_total > 0 {
        Some(round2((total_proy as f64 / ccpp_total as f64) * 100.0))
    } else {
        None
    };

    json!({
        "disponible": true,
        "total_proyectos": total_proy,
        "costo_actualizado_total": costo,
        "pim_total": pim,
        "devengado_total": dev,
        "beneficiarios_total": agg.beneficiarios_total,
        "brecha_financiera": agg.brecha_financiera,
        "avance_financiero_pct": agg.avance_financiero_pct,
        "avance_costo_pct": avance_costo,
        "avance_ponderado_pct": agg.avance_ponderado_pct,
        "pim_por_ccpp": pim_por_ccpp,
        "proyectos_por_100_ccpp": proyectos_por_100_ccpp,
        "por_tipo": agg.por_tipo,
        "por_estado": agg.por_estado,
    })
}
