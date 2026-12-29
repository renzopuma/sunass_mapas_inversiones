use crate::common::{
    department_map, inversiones_nodo_data, is_t2_view, json_round2, macro_by_department, normalize,
    olmo_dir, region_unit_aliases, round2, safe_department_re, safe_n1_5_re, safe_n1_re,
    sha256_etag, t2_department_from_id, t2_display_nivel, t2_geojson_fallback_enabled,
    t2_metadata_file, t2_postgis_enabled, t2_unit_prefixes, view_definition, view_file_path,
    VALID_MACROS,
};
use serde_json::{json, Map, Value};
use sqlx::{PgPool, Postgres, QueryBuilder, Row};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap, HashSet},
    sync::OnceLock,
};

pub fn t2_properties(properties: &Map<String, Value>) -> Map<String, Value> {
    let mut enriched = properties.clone();
    let dept_existing = enriched
        .get("departamento")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let id_nodo = enriched
        .get("id_nodo")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let department = dept_existing.or_else(|| t2_department_from_id(id_nodo).map(str::to_string));

    if let Some(dept) = department {
        enriched.insert("departamento".to_string(), Value::String(dept.clone()));
        if !enriched.contains_key("unidad") {
            enriched.insert("unidad".to_string(), Value::String(dept.clone()));
        }
        if !enriched.contains_key("macro") {
            let macro_val = macro_by_department()
                .get(dept.as_str())
                .map(|s| Value::String((*s).to_string()))
                .unwrap_or(Value::Null);
            enriched.insert("macro".to_string(), macro_val);
        }
    }
    if let Some(n1c) = enriched.get("n1_canonico").cloned() {
        if !enriched.contains_key("n1_sintetico") {
            enriched.insert("n1_sintetico".to_string(), n1c);
        }
    } else if let Some(n1s) = enriched.get("n1_sintetico").cloned() {
        if !enriched.contains_key("n1_canonico") {
            enriched.insert("n1_canonico".to_string(), n1s);
        }
    }
    enriched
}

pub fn read_geojson(view: &str, map_mode: bool) -> Result<Value, String> {
    static CACHE: OnceLock<std::sync::RwLock<HashMap<(String, bool), Value>>> = OnceLock::new();
    let cache = CACHE.get_or_init(|| std::sync::RwLock::new(HashMap::new()));
    let key = (view.to_string(), map_mode);
    if let Ok(guard) = cache.read() {
        if let Some(val) = guard.get(&key) {
            return Ok(val.clone());
        }
    }
    let path = view_file_path(view, map_mode)
        .ok_or_else(|| format!("Vista '{view}' no tiene archivo configurado."))?;
    let text = std::fs::read_to_string(&path)
        .map_err(|e| format!("No se pudo leer {}: {e}", path.display()))?;
    let val: Value = serde_json::from_str(&text)
        .map_err(|e| format!("JSON inválido en {}: {e}", path.display()))?;
    if val.get("type").and_then(|v| v.as_str()) != Some("FeatureCollection")
        || !val.get("features").map(|v| v.is_array()).unwrap_or(false)
    {
        return Err(format!(
            "El artefacto {} no es un FeatureCollection válido.",
            path.display()
        ));
    }
    if let Ok(mut guard) = cache.write() {
        guard.insert(key, val.clone());
    }
    Ok(val)
}

pub fn requested_department(params: &HashMap<String, Vec<String>>) -> Result<Option<String>, String> {
    let values = match params.get("departamento") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro departamento solo puede aparecer una vez.".to_string());
    }
    let raw = values[0].trim();
    if raw.is_empty() {
        return Ok(None);
    }
    let normalized = normalize(raw);
    if !safe_department_re().is_match(&normalized) {
        return Err("El filtro departamento contiene caracteres no permitidos.".to_string());
    }
    let macro_val = params
        .get("macro")
        .and_then(|v| v.first())
        .map(|s| s.trim().to_uppercase())
        .unwrap_or_default();
    if normalized == "LIMA REGION" {
        if macro_val == "NORTE" {
            return Ok(Some(crate::common::LIMA_REGION_NORTE.to_string()));
        } else if macro_val == "SUR" {
            return Ok(Some(crate::common::LIMA_REGION_SUR.to_string()));
        }
    }
    department_map()
        .get(&normalized)
        .map(|&s| Some(s.to_string()))
        .ok_or_else(|| "La unidad territorial no está disponible en los artefactos versionados.".to_string())
}

pub fn requested_macro(params: &HashMap<String, Vec<String>>) -> Result<Option<String>, String> {
    let values = match params.get("macro") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro macro solo puede aparecer una vez.".to_string());
    }
    let raw_s = values[0].trim();
    if raw_s.is_empty() {
        return Ok(None);
    }
    let raw = normalize(raw_s);
    if !VALID_MACROS.contains(&raw.as_str()) {
        return Err(
            "La macro no es válida. Opciones permitidas: NORTE, CENTRO, SUR, ORIENTE, LIMA."
                .to_string(),
        );
    }
    Ok(Some(raw))
}

pub fn requested_unidad(params: &HashMap<String, Vec<String>>) -> Result<Option<String>, String> {
    let values = match params.get("unidad") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro unidad solo puede aparecer una vez.".to_string());
    }
    let raw_s = values[0].trim();
    if raw_s.is_empty() {
        return Ok(None);
    }
    let raw = normalize(raw_s);
    if !safe_department_re().is_match(&raw) {
        return Err("El filtro unidad contiene caracteres no permitidos.".to_string());
    }
    if let Some(&u) = department_map().get(&raw) {
        return Ok(Some(u.to_string()));
    }
    for (_, cand) in t2_unit_prefixes() {
        if normalize(cand) == raw {
            return Ok(Some((*cand).to_string()));
        }
    }
    Err("La unidad no está disponible en los artefactos versionados.".to_string())
}

pub fn requested_eje(params: &HashMap<String, Vec<String>>) -> Result<Option<i32>, String> {
    let values = match params.get("eje") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro eje solo puede aparecer una vez.".to_string());
    }
    let raw_s = values[0].trim();
    if raw_s.is_empty() {
        return Ok(None);
    }
    match raw_s.parse::<i32>() {
        Ok(v) if (1..=5).contains(&v) => Ok(Some(v)),
        _ => Err("El filtro eje debe ser un número entero entre 1 y 5.".to_string()),
    }
}

pub fn requested_n1(params: &HashMap<String, Vec<String>>) -> Result<Option<String>, String> {
    let values = match params.get("n1") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro n1 solo puede aparecer una vez.".to_string());
    }
    let raw_s = values[0].trim();
    if raw_s.is_empty() {
        return Ok(None);
    }
    let raw = normalize(raw_s);
    if !safe_n1_re().is_match(&raw) {
        return Err("El parámetro n1 tiene un formato no válido. Ejemplo: ICA_2".to_string());
    }
    Ok(Some(raw))
}

pub fn requested_n1_5(params: &HashMap<String, Vec<String>>) -> Result<Option<String>, String> {
    let values = match params.get("n1_5") {
        Some(v) => v,
        None => return Ok(None),
    };
    if values.len() > 1 {
        return Err("El filtro n1_5 solo puede aparecer una vez.".to_string());
    }
    let raw_s = values[0].trim();
    if raw_s.is_empty() {
        return Ok(None);
    }
    let raw = normalize(raw_s);
    if !safe_n1_5_re().is_match(&raw) {
        return Err("El parámetro n1_5 tiene un formato no válido. Ejemplo: ICA_2.1".to_string());
    }
    Ok(Some(raw))
}

fn prop_str<'a>(props: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    props.get(key).and_then(|v| v.as_str())
}

pub fn matches_scope(
    feature: &Value,
    view: &str,
    department: Option<&str>,
    macro_val: Option<&str>,
    eje: Option<i32>,
    n1: Option<&str>,
    n1_5: Option<&str>,
) -> bool {
    let empty = Map::new();
    let props = feature
        .get("properties")
        .and_then(|v| v.as_object())
        .unwrap_or(&empty);

    if let Some(n1_req) = n1 {
        if view == "t2-n1_5" || view == "t2-n2" {
            let feat_n1 = prop_str(props, "n1_sintetico")
                .or_else(|| prop_str(props, "n1_canonico"))
                .or_else(|| prop_str(props, "padre"))
                .unwrap_or("");
            if normalize(feat_n1) != normalize(n1_req) {
                return false;
            }
        }
    }

    if let Some(n1_5_req) = n1_5 {
        if view != "t2-n2" {
            return false;
        }
        let props_n1_5 = prop_str(props, "n1_fragmento")
            .or_else(|| prop_str(props, "n1_fragmento_original"))
            .or_else(|| prop_str(props, "padre"))
            .or_else(|| prop_str(props, "id_nodo"))
            .unwrap_or("");
        if normalize(props_n1_5) != normalize(n1_5_req) {
            return false;
        }
    }

    if is_t2_view(view) {
        if let Some(dept_req) = department {
            let t2_dept = prop_str(props, "departamento")
                .map(|s| s.to_string())
                .or_else(|| {
                    prop_str(props, "id_nodo")
                        .and_then(t2_department_from_id)
                        .map(str::to_string)
                })
                .unwrap_or_default();
            if normalize(&t2_dept) != normalize(dept_req) {
                return false;
            }
        }
    }

    if let Some(eje_req) = eje {
        if matches!(view, "eje" | "voronoi-pc" | "macro") {
            if let Some(val) = props.get("eje_olmo") {
                if !val.is_null() {
                    let parsed = val
                        .as_i64()
                        .map(|i| i as i32)
                        .or_else(|| val.as_str().and_then(|s| s.parse::<i32>().ok()));
                    if parsed != Some(eje_req) {
                        return false;
                    }
                }
            }
        }
    }

    if let Some(dept_req) = department {
        let req = normalize(dept_req);
        match view {
            "macros" => {
                let unidades = props
                    .get("unidades")
                    .and_then(|v| v.as_array())
                    .map(|arr| {
                        arr.iter()
                            .filter_map(|x| x.as_str())
                            .map(|s| normalize(s.trim()))
                            .collect::<Vec<_>>()
                    })
                    .unwrap_or_default();
                if !unidades.contains(&req) {
                    return false;
                }
            }
            "provincia" => {
                let ut = normalize(
                    prop_str(props, "unidad_territorial")
                        .or_else(|| prop_str(props, "departamento"))
                        .unwrap_or(""),
                );
                let nombdep = normalize(prop_str(props, "NOMBDEP").unwrap_or(""));
                if ut != req && nombdep != req {
                    return false;
                }
            }
            "region" => {
                let dep = normalize(
                    prop_str(props, "departamento")
                        .or_else(|| prop_str(props, "NOMBDEP"))
                        .or_else(|| prop_str(props, "unidad_territorial"))
                        .unwrap_or(""),
                );
                if dep != req {
                    return false;
                }
            }
            v if is_t2_view(v) => {}
            _ => {
                let dep = normalize(prop_str(props, "departamento").unwrap_or(""));
                if dep != req {
                    return false;
                }
            }
        }
    }

    if let Some(macro_req) = macro_val {
        match view {
            "macros" | "region" | "provincia" | "eje" => {
                if prop_str(props, "macro") != Some(macro_req) {
                    return false;
                }
            }
            "macro" | "voronoi-pc" => {
                let cell_macro = prop_str(props, "macro_distrito").or_else(|| prop_str(props, "macro"));
                if cell_macro != Some(macro_req) {
                    return false;
                }
            }
            v if is_t2_view(v) => {
                if prop_str(props, "macro") != Some(macro_req) {
                    return false;
                }
            }
            _ => {}
        }
    }

    true
}

pub fn canonical_eje_id(props: &Map<String, Value>) -> String {
    if let Some(id_eje) = prop_str(props, "id_eje") {
        if !id_eje.is_empty() {
            return id_eje.to_string();
        }
    }
    let dept = normalize(prop_str(props, "departamento").unwrap_or(""));
    let eje_num = props
        .get("eje_olmo")
        .map(|v| match v {
            Value::Number(n) => n.to_string(),
            Value::String(s) => s.clone(),
            _ => String::new(),
        })
        .unwrap_or_default();

    if dept.contains("LIMA METROPOLITANA") || dept == normalize(crate::common::LIMA_METROPOLITANA_CALLAO)
    {
        return format!("LIMA_METROPOLITANA_CALLAO_{eje_num}");
    }
    let clean_dept = dept.replace(' ', "_").replace('-', "_");
    format!("{clean_dept}_{eje_num}")
}

pub fn prepare_feature_list(view: &str, raw_features: &[Value]) -> Vec<Value> {
    let mut features = Vec::with_capacity(raw_features.len());
    for f in raw_features {
        let Some(f_obj) = f.as_object() else {
            continue;
        };
        let raw_props = f_obj
            .get("properties")
            .and_then(|v| v.as_object())
            .cloned()
            .unwrap_or_default();
        let mut clean_props: Map<String, Value> = raw_props
            .into_iter()
            .filter(|(k, _)| !k.starts_with('_'))
            .collect();
        if is_t2_view(view) {
            clean_props = t2_properties(&clean_props);
        }
        let mut feat_id = f_obj.get("id").cloned().filter(|v| !v.is_null());
        if feat_id.is_none() {
            let derived = match view {
                "macros" => clean_props.get("macro").cloned(),
                "region" => {
                    if !clean_props.contains_key("departamento") {
                        if let Some(nd) = clean_props.get("NOMBDEP").cloned() {
                            clean_props.insert("departamento".to_string(), nd);
                        }
                    }
                    clean_props
                        .get("id_region")
                        .or_else(|| clean_props.get("nombre_subsector"))
                        .or_else(|| clean_props.get("NOMBDEP"))
                        .or_else(|| clean_props.get("departamento"))
                        .cloned()
                }
                "provincia" => {
                    if !clean_props.contains_key("departamento") {
                        if let Some(v) = clean_props
                            .get("unidad_territorial")
                            .or_else(|| clean_props.get("NOMBDEP"))
                            .cloned()
                        {
                            clean_props.insert("departamento".to_string(), v);
                        }
                    }
                    if !clean_props.contains_key("provincia") {
                        if let Some(v) = clean_props.get("NOMBPROV").cloned() {
                            clean_props.insert("provincia".to_string(), v);
                        }
                    }
                    clean_props
                        .get("id_provincia")
                        .or_else(|| clean_props.get("IDPROV"))
                        .or_else(|| clean_props.get("NOMBPROV"))
                        .cloned()
                }
                "eje" => Some(Value::String(canonical_eje_id(&clean_props))),
                "voronoi-pc" | "macro" => clean_props.get("id_ccpp").cloned(),
                v if is_t2_view(v) => clean_props.get("id_nodo").cloned(),
                _ => None,
            };
            feat_id = derived;
        }
        let mut new_obj = f_obj.clone();
        new_obj.insert("properties".to_string(), Value::Object(clean_props));
        new_obj.insert("id".to_string(), feat_id.unwrap_or(Value::Null));
        features.push(Value::Object(new_obj));
    }
    features
}

pub fn summary_feature(feature: &Value, view: &str) -> Value {
    let empty = Map::new();
    let f_obj = feature.as_object().unwrap_or(&empty);
    let raw_props = f_obj
        .get("properties")
        .and_then(|v| v.as_object())
        .cloned()
        .unwrap_or_default();
    let mut props: Map<String, Value> = raw_props
        .into_iter()
        .filter(|(k, _)| !k.starts_with('_'))
        .collect();
    if is_t2_view(view) {
        props = t2_properties(&props);
    }
    let mut id_val = f_obj.get("id").cloned().filter(|v| !v.is_null());
    if id_val.is_none() {
        id_val = match view {
            "eje" => Some(Value::String(canonical_eje_id(&props))),
            "macros" => props.get("macro").cloned(),
            "region" => {
                if !props.contains_key("departamento") {
                    if let Some(nd) = props.get("NOMBDEP").cloned() {
                        props.insert("departamento".to_string(), nd);
                    }
                }
                props
                    .get("nombre_subsector")
                    .or_else(|| props.get("NOMBDEP"))
                    .or_else(|| props.get("departamento"))
                    .cloned()
            }
            "provincia" => {
                if !props.contains_key("departamento") {
                    if let Some(v) = props
                        .get("unidad_territorial")
                        .or_else(|| props.get("NOMBDEP"))
                        .cloned()
                    {
                        props.insert("departamento".to_string(), v);
                    }
                }
                if !props.contains_key("provincia") {
                    if let Some(v) = props.get("NOMBPROV").cloned() {
                        props.insert("provincia".to_string(), v);
                    }
                }
                props
                    .get("IDPROV")
                    .or_else(|| props.get("NOMBPROV"))
                    .cloned()
            }
            v if is_t2_view(v) => props.get("id_nodo").cloned(),
            "voronoi-pc" | "macro" => props.get("id_ccpp").cloned(),
            _ => None,
        };
    }
    let mut res = Map::new();
    res.insert("type".to_string(), Value::String("Feature".to_string()));
    res.insert("properties".to_string(), Value::Object(props));
    if let Some(id) = id_val {
        res.insert("id".to_string(), id);
    }
    Value::Object(res)
}

pub fn properties_from_features(features: &[Value]) -> Vec<String> {
    let mut keys = BTreeSet::new();
    for feat in features {
        if let Some(props) = feat.get("properties").and_then(|v| v.as_object()) {
            for k in props.keys() {
                if !k.starts_with('_') {
                    keys.insert(k.clone());
                }
            }
        }
    }
    keys.into_iter().collect()
}

pub async fn active_t2_geometry_version(pool: &PgPool, view: &str) -> Option<String> {
    if !t2_postgis_enabled() {
        return None;
    }
    sqlx::query_scalar::<_, String>(
        "SELECT geometry_version FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY updated_at DESC LIMIT 1",
    )
    .bind(view)
    .fetch_optional(pool)
    .await
    .ok()
    .flatten()
}

pub async fn n1_5_by_n2(pool: &PgPool) -> HashMap<String, String> {
    if t2_postgis_enabled() {
        if let Ok(rows) = sqlx::query(
            "SELECT node_id, parent_node_id FROM catalog_t2geometry WHERE level = 't2-n2' AND active = TRUE AND parent_node_id <> ''",
        )
        .fetch_all(pool)
        .await
        {
            if !rows.is_empty() {
                let mut map = HashMap::with_capacity(rows.len());
                for r in rows {
                    let n2: String = r.try_get("node_id").unwrap_or_default();
                    let n15: String = r.try_get("parent_node_id").unwrap_or_default();
                    if !n2.is_empty() && !n15.is_empty() {
                        map.insert(n2, n15);
                    }
                }
                if !map.is_empty() {
                    return map;
                }
            }
        }
    }
    let mut map = HashMap::new();
    if let Ok(data) = read_geojson("t2-n2", true) {
        if let Some(feats) = data.get("features").and_then(|v| v.as_array()) {
            for feat in feats {
                let Some(props) = feat.get("properties").and_then(|v| v.as_object()) else {
                    continue;
                };
                let n2_id = prop_str(props, "id_nodo").unwrap_or("").trim();
                let n1_5_id = prop_str(props, "n1_fragmento")
                    .or_else(|| prop_str(props, "n1_fragmento_original"))
                    .or_else(|| prop_str(props, "padre"))
                    .unwrap_or("")
                    .trim();
                if !n2_id.is_empty() && !n1_5_id.is_empty() {
                    map.insert(n2_id.to_string(), n1_5_id.to_string());
                }
            }
        }
    }
    map
}

pub async fn n2_by_n1_5(pool: &PgPool) -> HashMap<String, Vec<String>> {
    let mut by_parent: HashMap<String, Vec<String>> = HashMap::new();
    for (n2_id, n1_5_id) in n1_5_by_n2(pool).await {
        by_parent.entry(n1_5_id).or_default().push(n2_id);
    }
    by_parent
}

pub async fn postgis_node_cui_costs(
    pool: &PgPool,
    level: &str,
) -> (
    HashMap<String, HashSet<String>>,
    HashMap<String, f64>,
) {
    if level != "t2-n1" && level != "t2-n1_5" {
        return (HashMap::new(), HashMap::new());
    }
    let field = if level == "t2-n1" { "n1_id" } else { "n1_5_id" };
    let sql_pcp = format!(
        "SELECT DISTINCT a.{field}, ip.codigo_inversion, ip.costo_actualizado::float8 \
         FROM t2_ccpp_asignacion a \
         JOIN core_centropoblado cp ON cp.codigo_inei = a.ccpp_id \
         JOIN core_projectcentropoblado pcp ON pcp.centro_poblado_id = cp.id \
         JOIN core_investmentproject ip ON ip.id = pcp.project_id \
         WHERE a.{field} IS NOT NULL AND a.{field} <> ''"
    );

    let pcp_res = sqlx::query(&sql_pcp).fetch_all(pool).await;

    let mut pcp_by_node: HashMap<String, HashSet<String>> = HashMap::new();
    let mut cost_by_cui: HashMap<String, f64> = HashMap::new();
    if let Ok(rows) = pcp_res {
        for r in rows {
            let nid: Option<String> = r.try_get(0).ok();
            let cui: Option<String> = r.try_get(1).ok();
            let costo: Option<f64> = r.try_get(2).ok().flatten();
            if let (Some(nid), Some(cui)) = (nid, cui) {
                if !nid.is_empty() && !cui.is_empty() {
                    pcp_by_node.entry(nid).or_default().insert(cui.clone());
                    if let Some(c) = costo {
                        cost_by_cui.insert(cui, c);
                    }
                }
            }
        }
    }

    (pcp_by_node, cost_by_cui)
}

pub async fn node_project_stats_by_level(
    pool: &PgPool,
    level: &str,
) -> HashMap<String, (usize, f64)> {
    if level != "t2-n1" && level != "t2-n1_5" {
        return HashMap::new();
    }
    let (mut cuis_by_node, mut cost_by_cui) = postgis_node_cui_costs(pool, level).await;

    if let Some(data) = inversiones_nodo_data() {
        let por_nodo = data.get("por_nodo").and_then(|v| v.as_object());
        let proyectos = data.get("proyectos").and_then(|v| v.as_object());
        if let Some(pn) = por_nodo {
            if level == "t2-n1" {
                for (node_id, entries_val) in pn {
                    if safe_n1_re().is_match(node_id) {
                        if let Some(entries) = entries_val.as_array() {
                            let set = cuis_by_node.entry(node_id.clone()).or_default();
                            for entry in entries {
                                if let Some(cui) = entry
                                    .as_array()
                                    .and_then(|a| a.first())
                                    .and_then(|v| v.as_str())
                                {
                                    if !cui.is_empty() {
                                        set.insert(cui.to_string());
                                        if !cost_by_cui.contains_key(cui) {
                                            if let Some(c) = proyectos
                                                .and_then(|p| p.get(cui))
                                                .and_then(|p| p.get("costo_actualizado"))
                                                .and_then(|v| v.as_f64())
                                            {
                                                cost_by_cui.insert(cui.to_string(), c);
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            } else {
                let n2_map = n2_by_n1_5(pool).await;
                for (n1_5_id, n2_list) in n2_map {
                    let set = cuis_by_node.entry(n1_5_id).or_default();
                    for n2_id in n2_list {
                        if let Some(entries) = pn.get(&n2_id).and_then(|v| v.as_array()) {
                            for entry in entries {
                                if let Some(cui) = entry
                                    .as_array()
                                    .and_then(|a| a.first())
                                    .and_then(|v| v.as_str())
                                {
                                    if !cui.is_empty() {
                                        set.insert(cui.to_string());
                                        if !cost_by_cui.contains_key(cui) {
                                            if let Some(c) = proyectos
                                                .and_then(|p| p.get(cui))
                                                .and_then(|p| p.get("costo_actualizado"))
                                                .and_then(|v| v.as_f64())
                                            {
                                                cost_by_cui.insert(cui.to_string(), c);
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    cuis_by_node
        .into_iter()
        .map(|(nid, cuis)| {
            let count = cuis.len();
            let sum_cost: f64 = cuis.iter().filter_map(|c| cost_by_cui.get(c)).sum();
            (nid, (count, round2(sum_cost)))
        })
        .collect()
}

fn prefixes_for_department(department: &str) -> Vec<String> {
    let norm_dept = normalize(department);
    t2_unit_prefixes()
        .iter()
        .filter(|(_, d)| normalize(d) == norm_dept)
        .map(|(p, _)| p.clone())
        .collect()
}

fn prefixes_for_macro(macro_val: &str) -> Vec<String> {
    let norm_macro = normalize(macro_val);
    let mut all = Vec::new();
    for (&dept, &m) in macro_by_department() {
        if normalize(m) == norm_macro {
            all.extend(prefixes_for_department(dept));
        }
    }
    all
}

pub async fn t2_feature_source(
    pool: &PgPool,
    view: &str,
    map_mode: bool,
    department: Option<&str>,
    macro_val: Option<&str>,
    n1: Option<&str>,
    n1_5: Option<&str>,
) -> Result<(Vec<Value>, Map<String, Value>), String> {
    if t2_postgis_enabled() {
        let mut qb: QueryBuilder<Postgres> = QueryBuilder::new(
            "SELECT level, node_id, parent_node_id, source_node_id, geometry_version, properties, metadata, ST_AsGeoJSON(geometry, 6) AS geom_geojson \
             FROM catalog_t2geometry WHERE level = ",
        );
        qb.push_bind(view);
        qb.push(" AND active = TRUE");

        if let Some(n15_val) = n1_5 {
            qb.push(" AND parent_node_id = ").push_bind(n15_val);
        } else if let Some(n1_val) = n1 {
            let dot_prefix = format!("{n1_val}.%");
            qb.push(" AND (parent_node_id = ")
                .push_bind(n1_val)
                .push(" OR parent_node_id LIKE ")
                .push_bind(dot_prefix.clone())
                .push(" OR node_id LIKE ")
                .push_bind(dot_prefix)
                .push(")");
        } else if let Some(dept_val) = department {
            let prefixes = prefixes_for_department(dept_val);
            if !prefixes.is_empty() {
                qb.push(" AND (");
                for (i, p) in prefixes.iter().enumerate() {
                    if i > 0 {
                        qb.push(" OR ");
                    }
                    qb.push("node_id LIKE ")
                        .push_bind(format!("{p}_%"))
                        .push(" OR node_id = ")
                        .push_bind(p.clone());
                }
                qb.push(")");
            } else {
                qb.push(" AND (node_id LIKE ")
                    .push_bind(format!("{dept_val}_%"))
                    .push(" OR node_id = ")
                    .push_bind(dept_val)
                    .push(")");
            }
        } else if let Some(m_val) = macro_val {
            let prefixes = prefixes_for_macro(m_val);
            if !prefixes.is_empty() {
                qb.push(" AND (");
                for (i, p) in prefixes.iter().enumerate() {
                    if i > 0 {
                        qb.push(" OR ");
                    }
                    qb.push("node_id LIKE ")
                        .push_bind(format!("{p}_%"))
                        .push(" OR node_id = ")
                        .push_bind(p.clone());
                }
                qb.push(")");
            }
        }

        qb.push(" ORDER BY node_id ASC, updated_at DESC");

        if let Ok(rows) = qb.build().fetch_all(pool).await {
            if !rows.is_empty() {
                let project_stats = if view == "t2-n1" || view == "t2-n1_5" {
                    Some(node_project_stats_by_level(pool, view).await)
                } else {
                    None
                };

                let mut versions_set = BTreeSet::new();
                let mut first_meta: Map<String, Value> = Map::new();
                let mut features = Vec::with_capacity(rows.len());

                for (idx, r) in rows.into_iter().enumerate() {
                    let row_level: String = r.try_get("level").unwrap_or_default();
                    let node_id: String = r.try_get("node_id").unwrap_or_default();
                    let parent_node_id: Option<String> = r.try_get("parent_node_id").ok().flatten();
                    let source_node_id: Option<String> = r.try_get("source_node_id").ok().flatten();
                    let geom_ver: String = r.try_get("geometry_version").unwrap_or_default();
                    let props_val: Value = r.try_get("properties").unwrap_or_else(|_| json!({}));
                    let meta_val: Value = r.try_get("metadata").unwrap_or_else(|_| json!({}));
                    let geom_str: String = r.try_get("geom_geojson").unwrap_or_default();

                    versions_set.insert(geom_ver.clone());
                    if idx == 0 {
                        if let Some(m) = meta_val.as_object() {
                            first_meta = m.clone();
                        }
                    }

                    let mut props = props_val.as_object().cloned().unwrap_or_default();
                    props
                        .entry("id_nodo".to_string())
                        .or_insert_with(|| Value::String(node_id.clone()));
                    if let Some(src_id) = source_node_id {
                        props
                            .entry("source_node_id".to_string())
                            .or_insert_with(|| Value::String(src_id));
                    }
                    props
                        .entry("geometry_version".to_string())
                        .or_insert_with(|| Value::String(geom_ver));
                    if let Some(pid) = parent_node_id {
                        if !pid.is_empty() {
                            props
                                .entry("padre".to_string())
                                .or_insert_with(|| Value::String(pid));
                        }
                    }
                    let level_label = t2_display_nivel(&row_level).unwrap_or(row_level.as_str());
                    props
                        .entry("nivel".to_string())
                        .or_insert_with(|| Value::String(level_label.to_string()));

                    if let Some(ref stats) = project_stats {
                        let (n_proy, costo_proy) = stats.get(&node_id).copied().unwrap_or((0, 0.0));
                        props.insert("n_proyectos".to_string(), json!(n_proy));
                        props.insert("costo_proyectos".to_string(), json!(costo_proy));
                        props
                            .entry("costo_actualizado".to_string())
                            .or_insert_with(|| json!(costo_proy));
                    }

                    let geometry: Value =
                        serde_json::from_str(&geom_str).unwrap_or(Value::Null);
                    features.push(json!({
                        "type": "Feature",
                        "id": node_id,
                        "geometry": geometry,
                        "properties": props,
                    }));
                }

                let mut source_meta = Map::new();
                source_meta.insert("data_source".to_string(), json!("postgis"));
                source_meta.insert("fallback".to_string(), json!(false));
                source_meta.insert("fallback_reason".to_string(), Value::Null);
                source_meta.insert(
                    "geometry_versions".to_string(),
                    json!(versions_set.into_iter().collect::<Vec<_>>()),
                );
                source_meta.insert(
                    "hash_salida".to_string(),
                    first_meta.get("hash_salida").cloned().unwrap_or(Value::Null),
                );
                source_meta.insert(
                    "particion_version".to_string(),
                    first_meta
                        .get("particion_version")
                        .cloned()
                        .unwrap_or(Value::Null),
                );
                return Ok((features, source_meta));
            }
        }
    }

    if !t2_geojson_fallback_enabled() {
        return Err("fallback GeoJSON deshabilitado".to_string());
    }

    let data = read_geojson(view, map_mode)?;
    let features = data
        .get("features")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let t2_meta = t2_metadata_file();
    let mut source_meta = Map::new();
    source_meta.insert("data_source".to_string(), json!("geojson-cache"));
    source_meta.insert("fallback".to_string(), json!(true));
    source_meta.insert(
        "fallback_reason".to_string(),
        json!("PostGIS T2Geometry sin versión activa"),
    );
    source_meta.insert("geometry_versions".to_string(), json!([]));
    source_meta.insert(
        "hash_salida".to_string(),
        t2_meta.get("hash_salida").cloned().unwrap_or(Value::Null),
    );
    source_meta.insert(
        "particion_version".to_string(),
        t2_meta
            .get("particion_version")
            .cloned()
            .unwrap_or(Value::Null),
    );
    Ok((features, source_meta))
}

pub fn build_layer_payload(
    view: &str,
    department: Option<&str>,
    macro_val: Option<&str>,
    n1: Option<&str>,
    n1_5: Option<&str>,
    prepared: &[Value],
    source_meta: &Map<String, Value>,
) -> Result<(Vec<u8>, String), String> {
    let features: Vec<Value> = if department.is_none()
        && macro_val.is_none()
        && n1.is_none()
        && n1_5.is_none()
    {
        prepared.to_vec()
    } else {
        prepared
            .iter()
            .filter(|f| matches_scope(f, view, department, macro_val, None, n1, n1_5))
            .cloned()
            .collect()
    };

    let def = view_definition(view).ok_or_else(|| format!("Vista desconocida: {view}"))?;
    let total = features.len();
    let source_total = prepared.len();
    let props_keys = properties_from_features(prepared);

    let mut payload = Map::new();
    payload.insert("type".to_string(), json!("FeatureCollection"));
    payload.insert("features".to_string(), Value::Array(features));
    payload.insert("view".to_string(), json!(view));
    payload.insert("label".to_string(), json!(def.label));
    payload.insert("source".to_string(), json!(def.source));
    payload.insert(
        "department".to_string(),
        department.map(|s| json!(s)).unwrap_or(Value::Null),
    );
    payload.insert(
        "macro".to_string(),
        macro_val.map(|s| json!(s)).unwrap_or(Value::Null),
    );
    payload.insert("total".to_string(), json!(total));
    payload.insert("source_total".to_string(), json!(source_total));
    payload.insert("properties".to_string(), json!(props_keys));
    payload.insert("missing_metrics".to_string(), json!(def.missing_metrics));
    payload.insert(
        "aggregation".to_string(),
        json!("conteo de features; sin score agregado nuevo"),
    );

    if is_t2_view(view) || n1.is_some() || n1_5.is_some() {
        payload.insert("n1".to_string(), n1.map(|s| json!(s)).unwrap_or(Value::Null));
    }
    if let Some(n15_val) = n1_5 {
        payload.insert("n1_5".to_string(), json!(n15_val));
    }
    if is_t2_view(view) {
        let t2_meta = t2_metadata_file();
        let hash_salida = source_meta
            .get("hash_salida")
            .filter(|v| !v.is_null())
            .or_else(|| t2_meta.get("hash_salida"))
            .cloned()
            .unwrap_or(Value::Null);
        let particion_version = source_meta
            .get("particion_version")
            .filter(|v| !v.is_null())
            .or_else(|| t2_meta.get("particion_version"))
            .cloned()
            .unwrap_or(Value::Null);

        payload.insert("dataset".to_string(), json!("T-v2"));
        payload.insert("nivel".to_string(), json!(def.t2_level.unwrap_or("")));
        payload.insert("hash_salida".to_string(), hash_salida.clone());
        payload.insert("particion_version".to_string(), particion_version.clone());
        payload.insert(
            "data_source".to_string(),
            source_meta.get("data_source").cloned().unwrap_or(Value::Null),
        );
        payload.insert(
            "fallback".to_string(),
            json!(source_meta
                .get("fallback")
                .and_then(|v| v.as_bool())
                .unwrap_or(false)),
        );
        payload.insert(
            "fallback_reason".to_string(),
            source_meta
                .get("fallback_reason")
                .cloned()
                .unwrap_or(Value::Null),
        );
        payload.insert(
            "geometry_versions".to_string(),
            source_meta
                .get("geometry_versions")
                .cloned()
                .unwrap_or_else(|| json!([])),
        );
        payload.insert(
            "t2_metadata".to_string(),
            json!({
                "hash_salida": hash_salida,
                "particion_version": particion_version,
                "canonicalizacion": t2_meta.get("canonicalizacion").cloned().unwrap_or_else(|| json!({})),
            }),
        );
    }

    let body = serde_json::to_vec(&Value::Object(payload))
        .map_err(|e| format!("Error serializando capa: {e}"))?;
    let etag = sha256_etag(&body);
    Ok((body, etag))
}

pub async fn view_properties(pool: &PgPool, view: &str) -> Result<Vec<String>, String> {
    if is_t2_view(view) {
        if t2_postgis_enabled() {
            if let Ok(rows) = sqlx::query(
                "SELECT properties FROM catalog_t2geometry WHERE level = $1 AND active = TRUE LIMIT 50",
            )
            .bind(view)
            .fetch_all(pool)
            .await
            {
                if !rows.is_empty() {
                    let feats: Vec<Value> = rows
                        .into_iter()
                        .map(|r| {
                            let props: Value = r.try_get("properties").unwrap_or_else(|_| json!({}));
                            json!({ "properties": props })
                        })
                        .collect();
                    return Ok(properties_from_features(&feats));
                }
            }
        }
        if t2_geojson_fallback_enabled() {
            let data = read_geojson(view, true)?;
            let feats = data
                .get("features")
                .and_then(|v| v.as_array())
                .map(|a| a.iter().take(50).cloned().collect::<Vec<_>>())
                .unwrap_or_default();
            return Ok(properties_from_features(&feats));
        }
        return Err("fallback GeoJSON deshabilitado".to_string());
    }
    let data = read_geojson(view, true)?;
    let feats = data
        .get("features")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    Ok(properties_from_features(&feats))
}

pub async fn metadata_for(pool: &PgPool, view: &str) -> Result<Value, String> {
    let def = view_definition(view).ok_or_else(|| format!("Vista '{view}' desconocida"))?;
    let (feature_count, source_meta): (usize, Map<String, Value>) = if is_t2_view(view) {
        let mut pg_res: Option<(usize, Map<String, Value>)> = None;
        if t2_postgis_enabled() {
            if let Ok(count) = sqlx::query_scalar::<_, i64>(
                "SELECT COUNT(*) FROM catalog_t2geometry WHERE level = $1 AND active = TRUE",
            )
            .bind(view)
            .fetch_one(pool)
            .await
            {
                if count > 0 {
                    let first_meta = sqlx::query_scalar::<_, Value>(
                        "SELECT metadata FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY updated_at DESC LIMIT 1",
                    )
                    .bind(view)
                    .fetch_optional(pool)
                    .await
                    .ok()
                    .flatten()
                    .and_then(|v| v.as_object().cloned())
                    .unwrap_or_default();
                    let versions = sqlx::query_scalar::<_, String>(
                        "SELECT DISTINCT geometry_version FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY geometry_version",
                    )
                    .bind(view)
                    .fetch_all(pool)
                    .await
                    .unwrap_or_default();

                    let mut sm = Map::new();
                    sm.insert("data_source".to_string(), json!("postgis"));
                    sm.insert("fallback".to_string(), json!(false));
                    sm.insert("fallback_reason".to_string(), Value::Null);
                    sm.insert("geometry_versions".to_string(), json!(versions));
                    sm.insert(
                        "hash_salida".to_string(),
                        first_meta.get("hash_salida").cloned().unwrap_or(Value::Null),
                    );
                    sm.insert(
                        "particion_version".to_string(),
                        first_meta
                            .get("particion_version")
                            .cloned()
                            .unwrap_or(Value::Null),
                    );
                    pg_res = Some((count as usize, sm));
                }
            }
        }
        if let Some(res) = pg_res {
            res
        } else if t2_geojson_fallback_enabled() {
            let data = read_geojson(view, false)?;
            let count = data
                .get("features")
                .and_then(|v| v.as_array())
                .map(|a| a.len())
                .unwrap_or(0);
            let t2_meta = t2_metadata_file();
            let mut sm = Map::new();
            sm.insert("data_source".to_string(), json!("geojson-cache"));
            sm.insert("fallback".to_string(), json!(true));
            sm.insert(
                "fallback_reason".to_string(),
                json!("PostGIS T2Geometry sin versión activa"),
            );
            sm.insert("geometry_versions".to_string(), json!([]));
            sm.insert(
                "hash_salida".to_string(),
                t2_meta.get("hash_salida").cloned().unwrap_or(Value::Null),
            );
            sm.insert(
                "particion_version".to_string(),
                t2_meta
                    .get("particion_version")
                    .cloned()
                    .unwrap_or(Value::Null),
            );
            (count, sm)
        } else {
            return Err("fallback GeoJSON deshabilitado".to_string());
        }
    } else {
        let data = read_geojson(view, false)?;
        let count = data
            .get("features")
            .and_then(|v| v.as_array())
            .map(|a| a.len())
            .unwrap_or(0);
        let mut sm = Map::new();
        sm.insert("data_source".to_string(), json!("geojson-cache"));
        sm.insert("fallback".to_string(), json!(false));
        sm.insert("fallback_reason".to_string(), Value::Null);
        sm.insert("geometry_versions".to_string(), json!([]));
        (count, sm)
    };

    let filter_spec = match view {
        "t2-n2" => "departamento, macro, unidad, n1, n1_5",
        "t2-n1_5" => "departamento, macro, unidad, n1",
        v if is_t2_view(v) => "departamento, macro, unidad",
        "macros" => "macro",
        _ => "departamento",
    };

    let props = view_properties(pool, view).await?;
    let mut obj = Map::new();
    obj.insert("view".to_string(), json!(view));
    obj.insert("label".to_string(), json!(def.label));
    obj.insert("source".to_string(), json!(def.source));
    obj.insert("geometry".to_string(), json!(def.geometry));
    obj.insert("feature_count".to_string(), json!(feature_count));
    obj.insert("properties".to_string(), json!(props));
    obj.insert("filter".to_string(), json!(filter_spec));
    obj.insert("missing_metrics".to_string(), json!(def.missing_metrics));

    if is_t2_view(view) {
        let t2_meta = t2_metadata_file();
        obj.insert("dataset".to_string(), json!("T-v2"));
        obj.insert("nivel".to_string(), json!(def.t2_level.unwrap_or("")));
        obj.insert(
            "hash_salida".to_string(),
            source_meta
                .get("hash_salida")
                .filter(|v| !v.is_null())
                .or_else(|| t2_meta.get("hash_salida"))
                .cloned()
                .unwrap_or(Value::Null),
        );
        obj.insert(
            "particion_version".to_string(),
            source_meta
                .get("particion_version")
                .filter(|v| !v.is_null())
                .or_else(|| t2_meta.get("particion_version"))
                .cloned()
                .unwrap_or(Value::Null),
        );
        obj.insert(
            "data_source".to_string(),
            source_meta.get("data_source").cloned().unwrap_or(Value::Null),
        );
        obj.insert(
            "fallback".to_string(),
            json!(source_meta
                .get("fallback")
                .and_then(|v| v.as_bool())
                .unwrap_or(false)),
        );
        obj.insert(
            "fallback_reason".to_string(),
            source_meta
                .get("fallback_reason")
                .cloned()
                .unwrap_or(Value::Null),
        );
        obj.insert(
            "geometry_versions".to_string(),
            source_meta
                .get("geometry_versions")
                .cloned()
                .unwrap_or_else(|| json!([])),
        );
    }
    Ok(Value::Object(obj))
}

pub fn voronoi_quality() -> Value {
    static VQ: OnceLock<Value> = OnceLock::new();
    VQ.get_or_init(|| {
        let fallback = json!({
            "expected_axis_groups": 0,
            "axis_groups_with_sites": 0,
            "axis_groups_without_sites": [],
            "point_count": 0,
            "cell_count": 0,
            "point_cell_integrity": false,
            "axis_coverage_integrity": false,
            "warnings": ["No se encontró el diagnóstico de cobertura CCPP↔Voronoi."],
        });
        let path = olmo_dir()
            .join("resultados_voronoi")
            .join("resultado_voronoi_olmoearth.json");
        let Ok(text) = std::fs::read_to_string(path) else {
            return fallback;
        };
        let Ok(result) = serde_json::from_str::<Value>(&text) else {
            return fallback;
        };
        let validation = result.get("validacion").and_then(|v| v.as_object());
        let empty_axes = result
            .get("ejes_sin_sitio")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        let expected = validation
            .and_then(|v| v.get("grupos_eje_esperados"))
            .cloned()
            .unwrap_or_else(|| result.get("ejes").cloned().unwrap_or(json!(0)));
        let with_sites = validation
            .and_then(|v| v.get("grupos_eje_con_sitio"))
            .cloned()
            .unwrap_or_else(|| {
                json!(result
                    .get("voronoi")
                    .and_then(|v| v.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0))
            });
        let point_cell_integrity = validation
            .and_then(|v| v.get("relacion_punto_celda_1_a_1"))
            .and_then(|v| v.as_bool())
            .unwrap_or_else(|| {
                let psc = validation
                    .and_then(|v| v.get("puntos_sin_celda"))
                    .and_then(|v| v.as_i64())
                    .unwrap_or(1);
                let csp = validation
                    .and_then(|v| v.get("celdas_sin_punto"))
                    .and_then(|v| v.as_i64())
                    .unwrap_or(1);
                psc == 0 && csp == 0 && result.get("sitios") == result.get("celdas")
            });
        let mut warnings = result
            .get("advertencias")
            .and_then(|v| v.as_array())
            .cloned()
            .unwrap_or_default();
        if !empty_axes.is_empty() && warnings.is_empty() {
            warnings.push(json!(
                "Hay ejes territoriales sin CCPP; no tienen celda Voronoi."
            ));
        }
        let axis_cov = validation
            .and_then(|v| v.get("cobertura_ejes_completa"))
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        json!({
            "expected_axis_groups": expected,
            "axis_groups_with_sites": with_sites,
            "axis_groups_without_sites": empty_axes,
            "point_count": result.get("sitios").cloned().unwrap_or(json!(0)),
            "cell_count": result.get("celdas").cloned().unwrap_or(json!(0)),
            "point_cell_integrity": point_cell_integrity,
            "axis_coverage_integrity": axis_cov,
            "warnings": warnings,
        })
    })
    .clone()
}

pub fn population_quality() -> Value {
    static PQ: OnceLock<Value> = OnceLock::new();
    PQ.get_or_init(|| {
        let diag_dir = olmo_dir().join("diagnostico_extra");
        let features_file = diag_dir.join("features_distrito.csv");
        let axis_file = diag_dir.join("diagnostico_eje.csv");
        let Ok(mut rdr_d) = csv::Reader::from_path(features_file) else {
            return json!({"districts": 0, "districts_without_population": 0, "axes_without_population": 0});
        };
        let Ok(mut rdr_a) = csv::Reader::from_path(axis_file) else {
            return json!({"districts": 0, "districts_without_population": 0, "axes_without_population": 0});
        };
        let d_headers = rdr_d.headers().ok().cloned();
        let d_pob_idx = d_headers
            .as_ref()
            .and_then(|h| h.iter().position(|x| x.trim_start_matches('\u{feff}') == "poblacion"));
        let mut districts = 0usize;
        let mut districts_without_population = 0usize;
        for rec in rdr_d.records().flatten() {
            districts += 1;
            let val = d_pob_idx
                .and_then(|i| rec.get(i))
                .and_then(|s| s.parse::<f64>().ok())
                .unwrap_or(0.0);
            if val == 0.0 {
                districts_without_population += 1;
            }
        }
        let a_headers = rdr_a.headers().ok().cloned();
        let a_pob_idx = a_headers.as_ref().and_then(|h| {
            h.iter()
                .position(|x| x.trim_start_matches('\u{feff}') == "poblacion")
                .or_else(|| h.iter().position(|x| x.trim_start_matches('\u{feff}') == "poblacion_total"))
        });
        let mut axes_without_population = 0usize;
        for rec in rdr_a.records().flatten() {
            let val = a_pob_idx
                .and_then(|i| rec.get(i))
                .and_then(|s| s.parse::<f64>().ok())
                .unwrap_or(0.0);
            if val == 0.0 {
                axes_without_population += 1;
            }
        }
        json!({
            "districts": districts,
            "districts_without_population": districts_without_population,
            "axes_without_population": axes_without_population,
        })
    })
    .clone()
}

pub fn macro_summaries() -> Vec<Value> {
    let Ok(data) = read_geojson("macros", false) else {
        return Vec::new();
    };
    data.get("features")
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|f| f.get("properties").cloned())
                .collect()
        })
        .unwrap_or_default()
}

pub async fn t2_region_statistics(pool: &PgPool) -> HashMap<String, Map<String, Value>> {
    let mut result: HashMap<String, Map<String, Value>> = HashMap::new();
    for (view, count_key) in [("t2-n1", "t2_n1_count"), ("t2-n1_5", "t2_n1_5_count")] {
        let mut raw_props_list: Vec<Map<String, Value>> = Vec::new();
        if t2_postgis_enabled() {
            if let Ok(rows) = sqlx::query(
                "SELECT properties FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY node_id, updated_at DESC",
            )
            .bind(view)
            .fetch_all(pool)
            .await
            {
                for r in rows {
                    if let Ok(Value::Object(m)) = r.try_get::<Value, _>("properties") {
                        raw_props_list.push(m);
                    }
                }
            }
        }
        if raw_props_list.is_empty() && t2_geojson_fallback_enabled() {
            if let Ok(data) = read_geojson(view, true) {
                if let Some(feats) = data.get("features").and_then(|v| v.as_array()) {
                    for f in feats {
                        raw_props_list.push(
                            f.get("properties")
                                .and_then(|v| v.as_object())
                                .cloned()
                                .unwrap_or_default(),
                        );
                    }
                }
            }
        }
        let mut by_dept: HashMap<String, Vec<Map<String, Value>>> = HashMap::new();
        for raw_props in raw_props_list {
            let props = t2_properties(&raw_props);
            if let Some(dept) = prop_str(&props, "departamento").map(str::trim) {
                if !dept.is_empty() {
                    by_dept.entry(dept.to_string()).or_default().push(props);
                }
            }
        }
        for (dept, rows) in by_dept {
            let entry = result.entry(dept).or_default();
            entry.insert(count_key.to_string(), json!(rows.len()));
            if view != "t2-n1" {
                continue;
            }
            for (src_k, pub_k) in [
                ("n_ccpp", "ccpp_total"),
                ("n_ccpp_urbana", "ccpp_urbana"),
                ("n_ccpp_pequena_ciudad", "pc_count"),
            ] {
                let vals: Vec<i64> = rows
                    .iter()
                    .filter_map(|r| r.get(src_k).and_then(|v| v.as_i64()))
                    .collect();
                if !vals.is_empty() {
                    entry.insert(pub_k.to_string(), json!(vals.iter().sum::<i64>()));
                }
            }
            if let Some(pc) = entry.get("pc_count").cloned() {
                entry.insert("pequenas_ciudades_count".to_string(), pc);
            }
        }
    }
    result
}

pub async fn unit_summaries(pool: &PgPool) -> Vec<Value> {
    let mut reg_by_dept: HashMap<String, Vec<Map<String, Value>>> = HashMap::new();
    if let Ok(reg_data) = read_geojson("region", false) {
        if let Some(feats) = reg_data.get("features").and_then(|v| v.as_array()) {
            for feat in feats {
                if let Some(p) = feat.get("properties").and_then(|v| v.as_object()) {
                    let dep = prop_str(p, "departamento").unwrap_or("").trim();
                    if !dep.is_empty() {
                        reg_by_dept.entry(dep.to_string()).or_default().push(p.clone());
                    }
                }
            }
        }
    }

    struct AxisGroup {
        ejes: i64,
        ccpp_total: i64,
        ccpp_mayor_2k: i64,
        ccpp_fallback_eje: i64,
    }
    let mut groups: BTreeMap<String, AxisGroup> = BTreeMap::new();
    if let Ok(eje_data) = read_geojson("eje", false) {
        if let Some(feats) = eje_data.get("features").and_then(|v| v.as_array()) {
            for feat in feats {
                if let Some(p) = feat.get("properties").and_then(|v| v.as_object()) {
                    let dep = prop_str(p, "departamento").unwrap_or("").trim();
                    if dep.is_empty() {
                        continue;
                    }
                    let g = groups.entry(dep.to_string()).or_insert(AxisGroup {
                        ejes: 0,
                        ccpp_total: 0,
                        ccpp_mayor_2k: 0,
                        ccpp_fallback_eje: 0,
                    });
                    g.ejes += 1;
                    g.ccpp_total += p.get("ccpp_total").and_then(|v| v.as_i64()).unwrap_or(0);
                    g.ccpp_mayor_2k += p.get("ccpp_mayor_2k").and_then(|v| v.as_i64()).unwrap_or(0);
                    g.ccpp_fallback_eje +=
                        p.get("ccpp_fallback_eje").and_then(|v| v.as_i64()).unwrap_or(0);
                }
            }
        }
    }

    let t2_stats = t2_region_statistics(pool).await;
    let mut summaries = Vec::with_capacity(groups.len());
    for (dep, axis_metrics) in groups {
        let reg_p = reg_by_dept.get(&dep).and_then(|v| v.first());
        let get_i64 = |k: &str| {
            reg_p
                .and_then(|m| m.get(k))
                .and_then(|v| v.as_i64())
                .unwrap_or(0)
        };
        let prov_count = get_i64("provincias_count");
        let dist_count = get_i64("distritos");
        let pob_dist = get_i64("poblacion_distrital");
        let pc_c = get_i64("celdas_voronoi");
        let peq_c = get_i64("pequenas_ciudades_count");
        let aux_c = get_i64("auxiliares_count");
        let ccpp_cap = get_i64("ccpp_capturados_total");
        let pob_inf = get_i64("poblacion_area_influencia");
        let macro_label = reg_p
            .and_then(|m| m.get("macro"))
            .and_then(|v| v.as_str())
            .map(str::to_string)
            .or_else(|| macro_by_department().get(dep.as_str()).map(|s| (*s).to_string()))
            .unwrap_or_else(|| "CENTRO".to_string());

        let mut item = Map::new();
        item.insert("departamento".to_string(), json!(dep));
        item.insert("macro".to_string(), json!(macro_label));
        item.insert("ejes".to_string(), json!(axis_metrics.ejes));
        item.insert("provincias".to_string(), json!(prov_count));
        item.insert("distritos".to_string(), json!(dist_count));
        item.insert("poblacion_distrital".to_string(), json!(pob_dist));
        item.insert("pc_count".to_string(), json!(peq_c));
        item.insert("celdas_voronoi_count".to_string(), json!(pc_c));
        item.insert("pequenas_ciudades_count".to_string(), json!(peq_c));
        item.insert("auxiliares_count".to_string(), json!(aux_c));
        item.insert("ccpp_capturados_total".to_string(), json!(ccpp_cap));
        item.insert("poblacion_area_influencia".to_string(), json!(pob_inf));
        item.insert("ccpp_total".to_string(), json!(axis_metrics.ccpp_total));
        item.insert("ccpp_urbana".to_string(), Value::Null);
        item.insert("ccpp_mayor_2k".to_string(), json!(axis_metrics.ccpp_mayor_2k));
        item.insert(
            "ccpp_fallback_eje".to_string(),
            json!(axis_metrics.ccpp_fallback_eje),
        );
        if let Some(extra) = t2_stats.get(&dep) {
            for (k, v) in extra {
                item.insert(k.clone(), v.clone());
            }
        }
        summaries.push(Value::Object(item));
    }
    summaries
}

pub fn search_index() -> Value {
    static IDX: OnceLock<Value> = OnceLock::new();
    IDX.get_or_init(|| {
        let macros: Vec<Value> = macro_summaries()
            .into_iter()
            .map(|p| {
                json!({
                    "macro": p.get("macro").cloned().unwrap_or(Value::Null),
                    "nombre_macro": p.get("nombre_macro").cloned().unwrap_or(Value::Null),
                    "criterio_sedapal": p.get("criterio_sedapal").cloned().unwrap_or(Value::Null),
                    "unidades_count": p.get("unidades_count").cloned().unwrap_or(Value::Null),
                    "ejes_count": p.get("ejes_count").cloned().unwrap_or(Value::Null),
                    "celdas_voronoi": p.get("celdas_voronoi").cloned().unwrap_or(Value::Null),
                    "ccpp_capturados_total": p.get("ccpp_capturados_total").cloned().unwrap_or(Value::Null),
                })
            })
            .collect();

        let mut axes = Vec::new();
        if let Ok(eje_data) = read_geojson("eje", false) {
            if let Some(feats) = eje_data.get("features").and_then(|v| v.as_array()) {
                for f in feats {
                    let empty = Map::new();
                    let props = f.get("properties").and_then(|v| v.as_object()).unwrap_or(&empty);
                    axes.push(json!({
                        "departamento": props.get("departamento").cloned().unwrap_or(Value::Null),
                        "eje_olmo": props.get("eje_olmo").cloned().unwrap_or(Value::Null),
                        "macro": props.get("macro").cloned().unwrap_or(Value::Null),
                        "distritos": props.get("distritos").cloned().unwrap_or(Value::Null),
                        "provincias": props.get("provincias").cloned().unwrap_or(Value::Null),
                        "poblacion_distrital": props.get("poblacion_distrital").cloned().unwrap_or(Value::Null),
                        "ccpp_total": props.get("ccpp_total").cloned().unwrap_or(Value::Null),
                        "ccpp_mayor_2k": props.get("ccpp_mayor_2k").cloned().unwrap_or(Value::Null),
                        "pc_count": props.get("pc_count").cloned().unwrap_or(Value::Null),
                        "pequenas_ciudades_count": props.get("pequenas_ciudades_count").cloned().unwrap_or(Value::Null),
                        "auxiliares_count": props.get("auxiliares_count").cloned().unwrap_or(Value::Null),
                        "ccpp_capturados_total": props.get("ccpp_capturados_eje").cloned().unwrap_or(Value::Null),
                        "poblacion_area_influencia": props.get("poblacion_area_influencia_eje").cloned().unwrap_or(Value::Null),
                    }));
                }
            }
        }

        let mut sites = Vec::new();
        if let Ok(macro_data) = read_geojson("macro", false) {
            if let Some(feats) = macro_data.get("features").and_then(|v| v.as_array()) {
                for f in feats {
                    let empty = Map::new();
                    let props = f.get("properties").and_then(|v| v.as_object()).unwrap_or(&empty);
                    let coords = f
                        .get("geometry")
                        .and_then(|g| g.get("coordinates"))
                        .and_then(|c| c.as_array());
                    let lng = coords.and_then(|c| c.first()).cloned().unwrap_or(Value::Null);
                    let lat = coords.and_then(|c| c.get(1)).cloned().unwrap_or(Value::Null);
                    sites.push(json!({
                        "id_ccpp": props.get("id_ccpp").cloned().unwrap_or(Value::Null),
                        "nombre_ccpp": props.get("nombre_ccpp").cloned().unwrap_or(Value::Null),
                        "distrito": props.get("distrito").cloned().unwrap_or(Value::Null),
                        "provincia": props.get("provincia").cloned().unwrap_or(Value::Null),
                        "departamento": props.get("departamento").cloned().unwrap_or(Value::Null),
                        "eje_olmo": props.get("eje_olmo").cloned().unwrap_or(Value::Null),
                        "macro_distrito": props.get("macro_distrito").cloned().unwrap_or(Value::Null),
                        "categoria_semilla": props.get("categoria_semilla").cloned().unwrap_or(Value::Null),
                        "poblacion": props.get("poblacion").cloned().unwrap_or(Value::Null),
                        "ccpp_capturados_total": props.get("ccpp_capturados_total").cloned().unwrap_or(Value::Null),
                        "poblacion_area_influencia": props.get("poblacion_area_influencia").cloned().unwrap_or(Value::Null),
                        "metodo_seleccion": props.get("metodo_seleccion").cloned().unwrap_or(Value::Null),
                        "tipo_candidato": props.get("tipo_candidato").cloned().unwrap_or(Value::Null),
                        "lng": lng,
                        "lat": lat,
                    }));
                }
            }
        }

        json!({
            "macros": macros,
            "axes": axes,
            "sites": sites,
        })
    })
    .clone()
}

pub fn read_captured_index() -> Option<&'static Map<String, Value>> {
    static IDX: OnceLock<Option<Map<String, Value>>> = OnceLock::new();
    IDX.get_or_init(|| {
        let path = olmo_dir()
            .join("resultados_voronoi")
            .join("voronoi_capturados_por_celda.json");
        let text = std::fs::read_to_string(path).ok()?;
        let val: Value = serde_json::from_str(&text).ok()?;
        val.as_object().cloned()
    })
    .as_ref()
}

/// Returns `(sql_condition, bind_values)` for `t2_ccpp_asignacion a` (`a.ccpp_id`).
/// Bind placeholders start at `$1`.
pub fn t2_ccpp_assignment_where(
    clean_nivel: &str,
    clean_id: &str,
) -> Option<(String, Vec<String>)> {
    let norm_nivel = clean_nivel.trim().to_ascii_lowercase();
    let raw_id = clean_id.trim();
    if matches!(norm_nivel.as_str(), "nacional" | "pais") {
        return Some(("TRUE".to_string(), Vec::new()));
    }
    if raw_id.is_empty() {
        return None;
    }
    match norm_nivel.as_str() {
        "t2-n1" | "n1" => Some(("a.n1_id = $1".to_string(), vec![raw_id.to_string()])),
        "t2-n1_5" | "n1_5" | "n1.5" => {
            Some(("a.n1_5_id = $1".to_string(), vec![raw_id.to_string()]))
        }
        "t2-n2" | "n2" => Some(("a.n2_id = $1".to_string(), vec![raw_id.to_string()])),
        "region" | "departamento" | "t2-region" => {
            let norm_target = normalize(raw_id);
            let clave = norm_target
                .chars()
                .map(|c| if c.is_whitespace() || c == '-' { '_' } else { c })
                .collect::<String>();
            let mut prefixes: Vec<String> = t2_unit_prefixes()
                .iter()
                .filter(|(p, d)| {
                    normalize(d) == norm_target || normalize(p) == norm_target || *p == clave
                })
                .map(|(p, _)| p.clone())
                .collect();
            if let Some(aliases) = region_unit_aliases().get(clave.as_str()) {
                for &a in aliases {
                    if !prefixes.iter().any(|p| p == a) {
                        prefixes.push(a.to_string());
                    }
                }
            }
            if prefixes.is_empty() {
                prefixes.push(clave);
            }
            build_prefix_or_clause(&prefixes)
        }
        "macro" | "macros" | "t2-macro" => {
            let all_prefixes = prefixes_for_macro(raw_id);
            if all_prefixes.is_empty() {
                None
            } else {
                build_prefix_or_clause(&all_prefixes)
            }
        }
        _ => None,
    }
}

fn build_prefix_or_clause(prefixes: &[String]) -> Option<(String, Vec<String>)> {
    if prefixes.is_empty() {
        return None;
    }
    let mut clauses = Vec::with_capacity(prefixes.len());
    let mut binds = Vec::with_capacity(prefixes.len() * 2);
    for p in prefixes {
        let idx1 = binds.len() + 1;
        let idx2 = binds.len() + 2;
        clauses.push(format!("(a.n1_id LIKE ${idx1} OR a.n1_id = ${idx2})"));
        binds.push(format!("{p}_%"));
        binds.push(p.clone());
    }
    Some((format!("({})", clauses.join(" OR ")), binds))
}

pub async fn get_brechas_censo(pool: &PgPool, nivel: &str, id_entidad: &str) -> Value {
    let empty = json!({
        "ccpp_total": 0,
        "ccpp_con_censo": 0,
        "poblacion_censada": 0,
        "viviendas_ocupadas": 0,
        "agua_red_publica_pct": null,
        "agua_sin_red_pct": null,
        "agua_sin_red_viv": null,
        "agua_red_publica_dentro_pct": null,
        "agua_red_publica_fuera_pct": null,
        "agua_pilon_pct": null,
        "agua_fuera_red_pct": null,
        "continuidad_24h_pct": null,
        "sin_continuidad_24h_pct": null,
        "sin_continuidad_24h_viv": null,
        "saneamiento_red_pct": null,
        "desague_sin_red_pct": null,
        "desague_sin_red_viv": null,
        "saneamiento_alternativo_pct": null,
        "sin_disposicion_sanitaria_pct": null,
        "educacion_baja_25mas_pct": null,
        "educacion_promedio_anios_25mas": null,
        "nbi_pct": null,
        "nbi_fuente": null,
        "fuente": "INEI Censo Nacional 2017",
    });

    let Some((where_sql, binds)) = t2_ccpp_assignment_where(nivel, id_entidad) else {
        return empty;
    };

    let count_sql = format!("SELECT COUNT(*) FROM t2_ccpp_asignacion a WHERE {where_sql}");
    let mut q_cnt = sqlx::query_scalar::<_, i64>(&count_sql);
    for b in &binds {
        q_cnt = q_cnt.bind(b);
    }
    let ccpp_total = q_cnt.fetch_one(pool).await.unwrap_or(0);
    if ccpp_total == 0 {
        return empty;
    }

    let agg_sql = format!(
        "SELECT
            COUNT(c.id)::bigint AS ccpp_con_censo,
            COALESCE(SUM(c.poblacion_censada), 0)::bigint AS pob_total,
            COALESCE(SUM(c.viviendas_ocupantes_presentes), 0)::bigint AS viv_total,
            SUM(c.viviendas_agua_respuesta)::float8 AS viv_agua,
            SUM(c.agua_red_publica_pct * c.viviendas_agua_respuesta)::float8 AS agua_pond,
            SUM(c.agua_red_publica_dentro_pct * c.viviendas_agua_respuesta)::float8 AS agua_dentro_pond,
            SUM(c.agua_red_publica_fuera_pct * c.viviendas_agua_respuesta)::float8 AS agua_fuera_pond,
            SUM(c.agua_pilon_pct * c.viviendas_agua_respuesta)::float8 AS agua_pilon_pond,
            SUM(c.agua_fuera_red_pct * c.viviendas_agua_respuesta)::float8 AS agua_fuera_red_pond,
            SUM(c.viviendas_continuidad_respuesta)::float8 AS viv_cont,
            SUM(c.agua_servicio_diario_pct * c.viviendas_continuidad_respuesta)::float8 AS cont_pond,
            SUM(c.viviendas_saneamiento_respuesta)::float8 AS viv_san,
            SUM(c.desague_red_publica_pct * c.viviendas_saneamiento_respuesta)::float8 AS san_pond,
            SUM(c.saneamiento_alternativo_pct * c.viviendas_saneamiento_respuesta)::float8 AS san_alt_pond,
            SUM(c.sin_disposicion_sanitaria_pct * c.viviendas_saneamiento_respuesta)::float8 AS sin_disp_pond,
            SUM(CASE WHEN c.nbi_poblacion_al_menos_una_pct IS NOT NULL THEN c.poblacion_censada END)::float8 AS pob_nbi,
            SUM(CASE WHEN c.nbi_poblacion_al_menos_una_pct IS NOT NULL THEN c.nbi_poblacion_al_menos_una_pct * c.poblacion_censada END)::float8 AS nbi_pond,
            SUM(c.personas_25mas_educacion_respuesta)::float8 AS pers_edu,
            SUM(c.educacion_baja_25mas_pct * c.personas_25mas_educacion_respuesta)::float8 AS edu_baja_pond,
            SUM(c.educacion_promedio_anios_25mas * c.personas_25mas_educacion_respuesta)::float8 AS edu_prom_pond
         FROM core_centropobladocenso2017 c
         JOIN core_centropoblado cp ON cp.id = c.centro_poblado_id
         WHERE cp.codigo_inei IN (SELECT a.ccpp_id FROM t2_ccpp_asignacion a WHERE {where_sql})"
    );
    let mut q_agg = sqlx::query(&agg_sql);
    for b in &binds {
        q_agg = q_agg.bind(b);
    }
    let Ok(r) = q_agg.fetch_one(pool).await else {
        return empty;
    };

    let ccpp_con_censo: i64 = r.try_get("ccpp_con_censo").unwrap_or(0);
    let pob_total: i64 = r.try_get("pob_total").unwrap_or(0);
    let viv_total: i64 = r.try_get("viv_total").unwrap_or(0);
    let viv_agua: Option<f64> = r.try_get("viv_agua").ok().flatten();
    let viv_cont: Option<f64> = r.try_get("viv_cont").ok().flatten();
    let viv_san: Option<f64> = r.try_get("viv_san").ok().flatten();
    let pob_nbi: Option<f64> = r.try_get("pob_nbi").ok().flatten();
    let pers_edu: Option<f64> = r.try_get("pers_edu").ok().flatten();

    let w_avg = |col: &str, denom: Option<f64>| -> Option<f64> {
        let pond: Option<f64> = r.try_get(col).ok().flatten();
        match (pond, denom) {
            (Some(p), Some(d)) if d != 0.0 => Some(round2(p / d)),
            _ => None,
        }
    };

    let agua_pct = w_avg("agua_pond", viv_agua);
    let agua_sin_red_pct = agua_pct.map(|v| round2(100.0 - v));
    let agua_sin_red_viv = match (agua_sin_red_pct, viv_agua) {
        (Some(pct), Some(va)) if va != 0.0 => Some((va * pct / 100.0).round() as i64),
        _ => None,
    };

    let cont_pct = w_avg("cont_pond", viv_cont);
    let sin_continuidad_24h_pct = cont_pct.map(|v| round2(100.0 - v));
    let sin_continuidad_24h_viv = match (sin_continuidad_24h_pct, viv_cont) {
        (Some(pct), Some(vc)) if vc != 0.0 => Some((vc * pct / 100.0).round() as i64),
        _ => None,
    };

    let san_pct = w_avg("san_pond", viv_san);
    let desague_sin_red_pct = san_pct.map(|v| round2(100.0 - v));
    let desague_sin_red_viv = match (desague_sin_red_pct, viv_san) {
        (Some(pct), Some(vs)) if vs != 0.0 => Some((vs * pct / 100.0).round() as i64),
        _ => None,
    };

    let sin_disp_pct = w_avg("sin_disp_pond", viv_san);
    let mut nbi_pct = w_avg("nbi_pond", pob_nbi);
    let nbi_fuente = if nbi_pct.is_some() {
        Some("nbi_poblacion_al_menos_una_pct")
    } else if let Some(sd) = sin_disp_pct {
        nbi_pct = Some(sd);
        Some("sin_disposicion_sanitaria_pct")
    } else {
        None
    };

    json!({
        "ccpp_total": ccpp_total,
        "ccpp_con_censo": ccpp_con_censo,
        "poblacion_censada": pob_total,
        "viviendas_ocupadas": viv_total,
        "agua_red_publica_pct": agua_pct,
        "agua_sin_red_pct": agua_sin_red_pct,
        "agua_sin_red_viv": agua_sin_red_viv,
        "agua_red_publica_dentro_pct": w_avg("agua_dentro_pond", viv_agua),
        "agua_red_publica_fuera_pct": w_avg("agua_fuera_pond", viv_agua),
        "agua_pilon_pct": w_avg("agua_pilon_pond", viv_agua),
        "agua_fuera_red_pct": w_avg("agua_fuera_red_pond", viv_agua),
        "continuidad_24h_pct": cont_pct,
        "sin_continuidad_24h_pct": sin_continuidad_24h_pct,
        "sin_continuidad_24h_viv": sin_continuidad_24h_viv,
        "saneamiento_red_pct": san_pct,
        "desague_sin_red_pct": desague_sin_red_pct,
        "desague_sin_red_viv": desague_sin_red_viv,
        "saneamiento_alternativo_pct": w_avg("san_alt_pond", viv_san),
        "sin_disposicion_sanitaria_pct": sin_disp_pct,
        "educacion_baja_25mas_pct": w_avg("edu_baja_pond", pers_edu),
        "educacion_promedio_anios_25mas": w_avg("edu_prom_pond", pers_edu),
        "nbi_pct": nbi_pct,
        "nbi_fuente": nbi_fuente,
        "fuente": "INEI Censo Nacional 2017",
    })
}

pub async fn load_t2_props_list(pool: &PgPool, view: &str) -> Vec<Map<String, Value>> {
    let mut raw_list: Vec<Map<String, Value>> = Vec::new();
    if t2_postgis_enabled() {
        if let Ok(rows) = sqlx::query(
            "SELECT node_id, properties FROM catalog_t2geometry WHERE level = $1 AND active = TRUE ORDER BY node_id, updated_at DESC",
        )
        .bind(view)
        .fetch_all(pool)
        .await
        {
            for r in rows {
                let node_id: String = r.try_get("node_id").unwrap_or_default();
                let mut props = r
                    .try_get::<Value, _>("properties")
                    .ok()
                    .and_then(|v| v.as_object().cloned())
                    .unwrap_or_default();
                if !node_id.is_empty()
                    && props
                        .get("id_nodo")
                        .and_then(|v| v.as_str())
                        .map(|s| s.is_empty())
                        .unwrap_or(true)
                {
                    props.insert("id_nodo".to_string(), Value::String(node_id));
                }
                raw_list.push(props);
            }
        }
    }
    if raw_list.is_empty() && t2_geojson_fallback_enabled() {
        if let Ok(data) = read_geojson(view, true) {
            if let Some(feats) = data.get("features").and_then(|v| v.as_array()) {
                for f in feats {
                    raw_list.push(
                        f.get("properties")
                            .and_then(|v| v.as_object())
                            .cloned()
                            .unwrap_or_default(),
                    );
                }
            }
        }
    }
    raw_list.iter().map(t2_properties).collect()
}

pub fn n1_parent_of_n1_5(props: &Map<String, Value>) -> String {
    let parent = prop_str(props, "n1_canonico")
        .or_else(|| prop_str(props, "n1_sintetico"))
        .or_else(|| prop_str(props, "padre"))
        .unwrap_or("")
        .trim();
    if !parent.is_empty() {
        return parent.to_string();
    }
    let node_id = prop_str(props, "id_nodo").unwrap_or("").trim();
    match node_id.split_once('.') {
        Some((head, _)) => head.to_string(),
        None => node_id.to_string(),
    }
}

pub fn aggregate_t2_territorio(
    props_list: &[&Map<String, Value>],
    n1_count: Option<usize>,
    n1_5_count: Option<usize>,
    regiones_count: Option<usize>,
    macros_count: Option<usize>,
) -> Value {
    let ccpp_total: i64 = props_list
        .iter()
        .map(|p| p.get("n_ccpp").and_then(|v| v.as_i64()).unwrap_or(0))
        .sum();
    let pc_total: i64 = props_list
        .iter()
        .map(|p| {
            p.get("n_ccpp_pequena_ciudad")
                .and_then(|v| v.as_i64())
                .unwrap_or(0)
        })
        .sum();
    let urbano_total: i64 = props_list
        .iter()
        .map(|p| {
            p.get("n_ccpp_urbana")
                .and_then(|v| v.as_i64())
                .unwrap_or(0)
        })
        .sum();
    let has_otros = props_list
        .iter()
        .any(|p| p.get("n_ccpp_otros").map(|v| !v.is_null()).unwrap_or(false));
    let rural_total: i64 = if has_otros {
        props_list
            .iter()
            .map(|p| p.get("n_ccpp_otros").and_then(|v| v.as_i64()).unwrap_or(0))
            .sum()
    } else {
        (ccpp_total - urbano_total - pc_total).max(0)
    };
    let pob_ints: Vec<i64> = props_list
        .iter()
        .filter_map(|p| {
            p.get("pob")
                .filter(|v| !v.is_null())
                .or_else(|| p.get("poblacion").filter(|v| !v.is_null()))
                .and_then(|v| v.as_i64().or_else(|| v.as_f64().map(|f| f as i64)))
        })
        .collect();
    let poblacion_total: Option<i64> = if pob_ints.is_empty() {
        None
    } else {
        Some(pob_ints.iter().sum())
    };

    let pct = |num: i64| -> Value {
        if ccpp_total > 0 {
            json_round2((num as f64 / ccpp_total as f64) * 100.0)
        } else {
            Value::Null
        }
    };

    let n_regiones = regiones_count.unwrap_or_else(|| {
        props_list
            .iter()
            .filter_map(|p| prop_str(p, "departamento"))
            .collect::<HashSet<_>>()
            .len()
    });
    let n_macros = macros_count.unwrap_or_else(|| {
        props_list
            .iter()
            .filter_map(|p| prop_str(p, "macro"))
            .collect::<HashSet<_>>()
            .len()
    });

    json!({
        "ccpp_total": ccpp_total,
        "pc_total": pc_total,
        "urbano_total": urbano_total,
        "rural_total": rural_total,
        "poblacion_total": poblacion_total,
        "ruralidad_pct": pct(rural_total),
        "pc_pct": pct(pc_total),
        "urbano_pct": pct(urbano_total),
        "n_n1": n1_count.unwrap_or(props_list.len()),
        "n_n1_5": n1_5_count,
        "n_regiones": n_regiones,
        "n_macros": n_macros,
    })
}

pub fn resolve_region_scope(
    raw_id: &str,
    n1_rows: &[Map<String, Value>],
) -> Option<(String, String, Vec<String>, Option<String>)> {
    let normalized = normalize(raw_id);
    let clave: String = normalized
        .chars()
        .map(|c| if c.is_whitespace() || c == '-' { '_' } else { c })
        .collect();

    if let Some(&dept) = department_map().get(&normalized) {
        let macro_name = macro_by_department().get(dept).map(|s| (*s).to_string());
        return Some((
            dept.to_string(),
            dept.to_string(),
            vec![dept.to_string()],
            macro_name,
        ));
    }

    if let Some(prefixes) = region_unit_aliases().get(clave.as_str()) {
        let t2_prefs = t2_unit_prefixes();
        let depts: Vec<String> = prefixes
            .iter()
            .filter_map(|&p| {
                t2_prefs
                    .iter()
                    .find(|(tp, _)| tp == p)
                    .map(|(_, d)| (*d).to_string())
            })
            .collect();
        if !depts.is_empty() {
            let macros: HashSet<&str> = depts
                .iter()
                .filter_map(|d| macro_by_department().get(d.as_str()).copied())
                .collect();
            let macro_name = if macros.len() == 1 {
                macros.into_iter().next().map(str::to_string)
            } else {
                None
            };
            return Some((clave, raw_id.trim().to_uppercase(), depts, macro_name));
        }
    }

    for p in n1_rows {
        let dep = prop_str(p, "departamento").unwrap_or("").trim();
        if !dep.is_empty() && normalize(dep) == normalized {
            let macro_name = prop_str(p, "macro")
                .map(str::to_string)
                .or_else(|| macro_by_department().get(dep).map(|s| (*s).to_string()));
            return Some((
                dep.to_string(),
                dep.to_string(),
                vec![dep.to_string()],
                macro_name,
            ));
        }
    }
    None
}
