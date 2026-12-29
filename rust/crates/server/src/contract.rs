use chrono::{Datelike, NaiveDate, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum MissingReason {
    #[serde(rename = "SIN_DATO")]
    SinDato,
    #[serde(rename = "FUERA_DE_COBERTURA")]
    FueraDeCobertura,
    #[serde(rename = "MUESTRA_INSUFICIENTE")]
    MuestraInsuficiente,
    #[serde(rename = "NO_APLICA")]
    NoAplica,
    #[serde(rename = "DATO_DUDOSO")]
    DatoDudoso,
    #[serde(rename = "NO_CALCULABLE")]
    NoCalculable,
    #[serde(rename = "VINCULO_DEBIL")]
    VinculoDebil,
}

impl MissingReason {
    pub fn as_str(self) -> &'static str {
        match self {
            MissingReason::SinDato => "SIN_DATO",
            MissingReason::FueraDeCobertura => "FUERA_DE_COBERTURA",
            MissingReason::MuestraInsuficiente => "MUESTRA_INSUFICIENTE",
            MissingReason::NoAplica => "NO_APLICA",
            MissingReason::DatoDudoso => "DATO_DUDOSO",
            MissingReason::NoCalculable => "NO_CALCULABLE",
            MissingReason::VinculoDebil => "VINCULO_DEBIL",
        }
    }
}

pub use rust_olmoearth::common::round2;

pub fn round1(v: f64) -> f64 {
    (v * 10.0).round() / 10.0
}

#[derive(Debug, Default)]
pub struct MetricParams {
    pub numerator: Option<f64>,
    pub denominator: Option<f64>,
    pub n_total: Option<i64>,
    pub n_with_value: Option<i64>,
    pub source: Option<String>,
    pub data_as_of: Option<String>,
    pub formula_version: Option<String>,
    pub missing_reason: Option<MissingReason>,
    pub unit_type: Option<String>,
    pub unit_code: Option<String>,
    pub unit_name: Option<String>,
    pub extra: Map<String, Value>,
}

/// Rust port of `apps/api/contract.py::metric`.
pub fn build_metric(params: MetricParams) -> Value {
    let mut reason_str = params.missing_reason.map(|r| r.as_str().to_string());

    let calc_value = match (params.numerator, params.denominator) {
        (_, None) => {
            if reason_str.is_none() {
                reason_str = Some(MissingReason::SinDato.as_str().to_string());
            }
            None
        }
        (_, Some(d)) if d == 0.0 => {
            if reason_str.is_none() {
                reason_str = Some(MissingReason::NoCalculable.as_str().to_string());
            }
            None
        }
        (Some(n), Some(d)) => Some(round2(100.0 * n / d)),
        (None, Some(_)) => {
            if reason_str.is_none() {
                reason_str = Some(MissingReason::SinDato.as_str().to_string());
            }
            None
        }
    };

    let coverage_pct = match (params.n_total, params.n_with_value) {
        (Some(nt), Some(nw)) if nt > 0 => Some(round2(100.0 * (nw as f64) / (nt as f64))),
        _ => None,
    };

    let mut obj = Map::new();
    obj.insert("value".to_string(), json!(calc_value));
    obj.insert("numerator".to_string(), json!(params.numerator));
    obj.insert("denominator".to_string(), json!(params.denominator));
    obj.insert("n_total".to_string(), json!(params.n_total));
    obj.insert("n_with_value".to_string(), json!(params.n_with_value));
    obj.insert("coverage_pct".to_string(), json!(coverage_pct));
    obj.insert("source".to_string(), json!(params.source));
    obj.insert("data_as_of".to_string(), json!(params.data_as_of));
    obj.insert("formula_version".to_string(), json!(params.formula_version));
    obj.insert("missing_reason".to_string(), json!(reason_str));
    obj.insert("unit_type".to_string(), json!(params.unit_type));
    obj.insert("unit_code".to_string(), json!(params.unit_code));
    obj.insert("unit_name".to_string(), json!(params.unit_name));
    obj.insert("uncertainty".to_string(), Value::Null);
    obj.insert("sensitivity".to_string(), Value::Null);
    for (k, v) in params.extra {
        obj.insert(k, v);
    }
    Value::Object(obj)
}

/// Rust port of `apps/analytics/rollup.py::calculate_service_metric`.
pub fn calculate_service_metric(
    censo_rows: &[(Option<i32>, Option<f64>)],
    n_total_ccpp: i64,
    unit_level: &str,
    unit_code: &str,
    unit_name: &str,
) -> Value {
    let mut d_total: i64 = 0;
    let mut n_total_calc: f64 = 0.0;
    let mut n_with_value: i64 = 0;
    let mut n_pequena: i64 = 0;

    for (den_opt, pct_opt) in censo_rows {
        if let (Some(den_cp), Some(pct_cp)) = (den_opt, pct_opt) {
            if *den_cp > 0 {
                d_total += *den_cp as i64;
                n_total_calc += (*den_cp as f64) * (100.0 - *pct_cp) / 100.0;
                n_with_value += 1;
                if *den_cp < 30 {
                    n_pequena += 1;
                }
            }
        }
    }

    let reason = if n_with_value == 0 || d_total == 0 {
        Some(MissingReason::SinDato)
    } else if d_total < 30 {
        Some(MissingReason::MuestraInsuficiente)
    } else {
        None
    };

    let mut extra = Map::new();
    extra.insert("n_ccpp_muestra_pequena".to_string(), json!(n_pequena));

    build_metric(MetricParams {
        numerator: if n_with_value > 0 && d_total > 0 {
            Some(round2(n_total_calc))
        } else {
            None
        },
        denominator: if n_with_value > 0 && d_total > 0 {
            Some(d_total as f64)
        } else {
            None
        },
        n_total: Some(n_total_ccpp),
        n_with_value: Some(n_with_value),
        source: Some("INEI · Censo 2017".to_string()),
        data_as_of: Some("2017".to_string()),
        formula_version: Some("rollup-v1".to_string()),
        missing_reason: reason,
        unit_type: Some(unit_level.to_string()),
        unit_code: Some(unit_code.to_string()),
        unit_name: Some(unit_name.to_string()),
        extra,
    })
}

pub fn bounded(v: f64) -> f64 {
    v.clamp(0.0, 100.0)
}

#[derive(Debug, Default)]
pub struct PriorityInput {
    pub agua_red_publica_pct: Option<f64>,
    pub desague_red_publica_pct: Option<f64>,
    pub nbi_poblacion_al_menos_una_pct: Option<f64>,
    pub sin_disposicion_sanitaria_pct: Option<f64>,
    pub educacion_baja_25mas_pct: Option<f64>,
    pub has_censo: bool,
    pub cuenca_nombre: Option<String>,
    pub cuenca_bivar_cls: Option<i16>,
    pub active_projects: i64,
}

pub fn compute_priority(input: &PriorityInput) -> Value {
    let mut components: Vec<Value> = Vec::new();
    let mut weighted_sum = 0.0_f64;
    let mut total_weight = 0.0_f64;

    if input.has_censo {
        if let Some(agua) = input.agua_red_publica_pct {
            let val = round2(bounded(100.0 - agua));
            components.push(json!({
                "code": "water_deficit",
                "label": "Déficit de agua por red pública",
                "value": val,
                "weight": 0.25,
                "source": "Censo 2017"
            }));
            weighted_sum += val * 0.25;
            total_weight += 0.25;
        }
        if let Some(desague) = input.desague_red_publica_pct {
            let val = round2(bounded(100.0 - desague));
            components.push(json!({
                "code": "sanitation_deficit",
                "label": "Déficit de alcantarillado / disposición",
                "value": val,
                "weight": 0.20,
                "source": "Censo 2017"
            }));
            weighted_sum += val * 0.20;
            total_weight += 0.20;
        }
        let nbi_val = input
            .nbi_poblacion_al_menos_una_pct
            .or(input.sin_disposicion_sanitaria_pct);
        if let Some(nbi) = nbi_val {
            let val = round2(bounded(nbi));
            components.push(json!({
                "code": "nbi",
                "label": "Población con Necesidades Básicas Insatisfechas (NBI)",
                "value": val,
                "weight": 0.20,
                "source": "Censo 2017"
            }));
            weighted_sum += val * 0.20;
            total_weight += 0.20;
        }
        if let Some(edu) = input.educacion_baja_25mas_pct {
            let val = round2(bounded(edu));
            components.push(json!({
                "code": "low_education",
                "label": "Baja educación (25 años o más)",
                "value": val,
                "weight": 0.05,
                "source": "Censo 2017"
            }));
            weighted_sum += val * 0.05;
            total_weight += 0.05;
        }
    }

    if let Some(bivar) = input.cuenca_bivar_cls {
        let aq_score = round2(bounded((bivar as f64 / 16.0) * 100.0));
        let cuenca_lbl = input.cuenca_nombre.as_deref().unwrap_or("");
        components.push(json!({
            "code": "aqueduct_risk",
            "label": format!("Riesgo y estrés hídrico 2050 en {cuenca_lbl}"),
            "value": aq_score,
            "weight": 0.15,
            "source": "WRI Aqueduct 4.0"
        }));
        weighted_sum += aq_score * 0.15;
        total_weight += 0.15;
    }

    let inv_val = if input.active_projects == 0 { 100.0 } else { 0.0 };
    components.push(json!({
        "code": "investment_gap",
        "label": "Brecha de inversión: sin proyecto activo",
        "value": inv_val,
        "weight": 0.15,
        "source": "MEF / SSI"
    }));
    weighted_sum += inv_val * 0.15;
    total_weight += 0.15;

    let score = if total_weight > 0.0 {
        weighted_sum / total_weight
    } else {
        50.0
    };

    let (urgency, urgency_label, recommendation) = if score >= 75.0 {
        (
            "CRITICA",
            "Prioridad Crítica",
            "Instalación integral de sistema de agua, saneamiento y protección de fuente.",
        )
    } else if score >= 60.0 {
        (
            "ALTA",
            "Prioridad Alta",
            "Ampliación de cobertura, micromedición y fortalecimiento del operador (EPS/JASS).",
        )
    } else if score >= 45.0 {
        (
            "MEDIA",
            "Prioridad Media",
            "Mantenimiento preventivo, desinfección y reducción de pérdidas.",
        )
    } else {
        (
            "BAJA",
            "Atendido / Monitoreo",
            "Seguimiento operacional y sostenibilidad de la prestación.",
        )
    };

    let confidence = round2((components.len() as f64 / 6.0).min(1.0));

    json!({
        "score": round1(score),
        "urgency": urgency,
        "urgency_label": urgency_label,
        "urgencia": urgency,
        "urgencia_label": urgency_label,
        "recommendation": recommendation,
        "formula_version": "decision-tree-2026-v2",
        "components": components,
        "active_projects": input.active_projects,
        "confidence": confidence,
        "cuenca_nombre": input.cuenca_nombre.clone().unwrap_or_else(|| "No asignada".to_string()),
        "warnings": [
            "Puntaje de decisión multicriterio; apoya la formulación de planes de inversión.",
            "Combina vulnerabilidad social (INEI), riesgo hídrico futuro (WRI) y brecha de proyectos (MEF)."
        ]
    })
}

pub fn safe_float(val: Option<&Value>) -> Option<f64> {
    let v = val?;
    match v {
        Value::Number(n) => n.as_f64().filter(|f| f.is_finite()),
        Value::String(s) => {
            let trimmed = s.trim();
            if trimmed.is_empty()
                || trimmed.eq_ignore_ascii_case("nan")
                || trimmed.eq_ignore_ascii_case("infinity")
                || trimmed.eq_ignore_ascii_case("-infinity")
            {
                None
            } else {
                trimmed.parse::<f64>().ok().filter(|f| f.is_finite())
            }
        }
        _ => None,
    }
}

pub fn first_num(raw: &Map<String, Value>, keys: &[&str]) -> Option<f64> {
    for k in keys {
        if let Some(f) = safe_float(raw.get(*k)) {
            return Some(f);
        }
    }
    None
}

pub fn calculate_months_since_last_accrual(raw_val: Option<&Value>, ref_date: Option<NaiveDate>) -> Option<i64> {
    let v = raw_val?;
    let s = match v {
        Value::String(s) => s.trim().to_string(),
        Value::Number(n) => n.to_string(),
        _ => return None,
    };
    if s.is_empty() {
        return None;
    }
    let today = ref_date.unwrap_or_else(|| Utc::now().date_naive());
    let (year, month) = if s.len() == 6 && s.chars().all(|c| c.is_ascii_digit()) {
        let y = s[0..4].parse::<i32>().ok()?;
        let m = s[4..6].parse::<u32>().ok()?;
        (y, m)
    } else if s.len() >= 7 && s.chars().nth(4) == Some('-') {
        let y = s[0..4].parse::<i32>().ok()?;
        let m = s[5..7].parse::<u32>().ok()?;
        (y, m)
    } else if s.len() == 7 && s.chars().nth(2) == Some('/') {
        let m = s[0..2].parse::<u32>().ok()?;
        let y = s[3..7].parse::<i32>().ok()?;
        (y, m)
    } else if s.len() == 10 && s.chars().nth(2) == Some('/') && s.chars().nth(5) == Some('/') {
        let m = s[3..5].parse::<u32>().ok()?;
        let y = s[6..10].parse::<i32>().ok()?;
        (y, m)
    } else {
        return None;
    };
    if !(1..=12).contains(&month) {
        return None;
    }
    let months = (today.year() - year) as i64 * 12 + (today.month() as i64 - month as i64);
    Some(months.max(0))
}

pub struct DevengadoInfo {
    pub devengado_acumulado: Option<f64>,
    pub devengado_acumulado_fuente: Option<String>,
    pub avance_financiero_calculado: Value,
    pub meses_desde_ultimo_devengado: Option<i64>,
}

pub fn extract_devengado_info(
    costo: Option<f64>,
    presupuesto_ejecutado: Option<f64>,
    raw: &Map<String, Value>,
) -> DevengadoInfo {
    let costo_val = costo.or_else(|| safe_float(raw.get("COSTO_ACTUALIZADO")));
    let mut devengado_acumulado = None;
    let mut devengado_fuente = None;

    if let Some(pe) = presupuesto_ejecutado {
        if pe >= 0.0 && pe.is_finite() {
            devengado_acumulado = Some(round2(pe));
            devengado_fuente = Some("presupuesto_ejecutado".to_string());
        }
    }
    if devengado_acumulado.is_none() {
        let dev_ant = safe_float(raw.get("DEVEN_ACUMUL_ANIO_ANT"));
        let dev_act = safe_float(raw.get("DEV_ANIO_ACTUAL"))
            .or_else(|| safe_float(raw.get("DEVENGUE")))
            .or_else(|| safe_float(raw.get("DEV_ANUAL")));
        if let (Some(ant), Some(act)) = (dev_ant, dev_act) {
            if ant >= 0.0 && act >= 0.0 {
                devengado_acumulado = Some(round2(ant + act));
                devengado_fuente = Some("payload: DEVEN_ACUMUL_ANIO_ANT + DEV_ANIO_ACTUAL".to_string());
            }
        }
    }

    let avance_financiero_calculado = match (devengado_acumulado, costo_val) {
        (Some(dev), Some(c)) if c > 0.0 => {
            if dev > c {
                json!("DATO_DUDOSO")
            } else {
                let pct = round2(100.0 * dev / c);
                if !(0.0..=100.0).contains(&pct) {
                    json!("DATO_DUDOSO")
                } else {
                    json!(pct)
                }
            }
        }
        _ => Value::Null,
    };

    let meses = calculate_months_since_last_accrual(raw.get("ULTIMO_DEVENGADO"), None);

    DevengadoInfo {
        devengado_acumulado,
        devengado_acumulado_fuente: devengado_fuente,
        avance_financiero_calculado,
        meses_desde_ultimo_devengado: meses,
    }
}

pub fn parse_mef_payload(raw: &Map<String, Value>) -> Map<String, Value> {
    let parse_str = |key: &str| -> Value {
        raw.get(key)
            .and_then(|v| match v {
                Value::String(s) => {
                    let t = s.trim();
                    if t.is_empty() { None } else { Some(json!(t)) }
                }
                Value::Null => None,
                other => {
                    let t = other.to_string();
                    let t = t.trim();
                    if t.is_empty() { None } else { Some(json!(t)) }
                }
            })
            .unwrap_or(Value::Null)
    };

    let parse_bool = |key: &str| -> Value {
        match raw.get(key) {
            Some(Value::Bool(b)) => json!(b),
            Some(Value::String(s)) => match s.trim().to_uppercase().as_str() {
                "SI" | "SÍ" | "TRUE" | "1" => json!(true),
                "NO" | "FALSE" | "0" => json!(false),
                _ => Value::Null,
            },
            _ => Value::Null,
        }
    };

    let beneficiarios = safe_float(raw.get("NUM_HABITANTES_BENEF")).map(|f| f as i64);
    let avance_fisico = safe_float(raw.get("AVANCE_FISICO"));
    let fecha_decl = parse_str("ULT_FEC_DECLA_ESTIM");
    let dev_info = extract_devengado_info(
        safe_float(raw.get("COSTO_ACTUALIZADO")),
        None,
        raw,
    );

    let fechas = json!({
        "inicio_ejecucion": parse_str("FEC_INI_EJECUCION"),
        "fin_ejecucion": parse_str("FEC_FIN_EJECUCION"),
        "declaracion_estimada": fecha_decl,
        "viabilidad": parse_str("FECHA_VIABILIDAD"),
        "registro": parse_str("FECHA_REGISTRO"),
        "inicio_ejecucion_fisica": parse_str("FEC_INI_EJECUCION"),
        "fin_ejecucion_fisica": parse_str("FEC_FIN_EJECUCION"),
    });

    let mut out = Map::new();
    out.insert("beneficiarios_declarados".to_string(), json!(beneficiarios));
    out.insert("avance_fisico".to_string(), json!(avance_fisico));
    out.insert("avance_fisico_fecha_declaracion".to_string(), fecha_decl);
    out.insert("etapa".to_string(), parse_str("ETAPA_F8"));
    out.insert("ultimo_devengado".to_string(), parse_str("ULTIMO_DEVENGADO"));
    out.insert("primer_devengado".to_string(), parse_str("PRIMER_DEVENGADO"));
    out.insert("monto_viable".to_string(), json!(safe_float(raw.get("MONTO_VIABLE"))));
    out.insert("alternativa".to_string(), parse_str("ALTERNATIVA"));
    out.insert("situacion".to_string(), parse_str("SITUACION"));
    out.insert("tiene_f8".to_string(), parse_bool("TIENE_F8"));
    out.insert("tiene_f9".to_string(), parse_bool("TIENE_F9"));
    out.insert("fechas".to_string(), fechas);
    out.insert("devengado_acumulado".to_string(), json!(dev_info.devengado_acumulado));
    out.insert("devengado_acumulado_fuente".to_string(), json!(dev_info.devengado_acumulado_fuente));
    out.insert("avance_financiero_calculado".to_string(), dev_info.avance_financiero_calculado);
    out.insert("meses_desde_ultimo_devengado".to_string(), json!(dev_info.meses_desde_ultimo_devengado));
    out.insert("presupuesto_planificado".to_string(), json!(first_num(raw, &["PIM_ANIO_ACTUAL", "PIM_ANUAL", "PIM_TOTAL"])));
    out.insert("presupuesto_ejecutado".to_string(), json!(dev_info.devengado_acumulado));
    out.insert("tipo_intervencion".to_string(), parse_str("TIPO_INVERSION"));
    out.insert("descripcion".to_string(), parse_str("ALTERNATIVA"));
    out.insert("pim_anio_actual".to_string(), json!(safe_float(raw.get("PIM_ANIO_ACTUAL"))));
    out.insert("pia_anio_actual".to_string(), json!(safe_float(raw.get("PIA_ANIO_ACTUAL"))));
    out.insert("certificado_anio_actual".to_string(), json!(safe_float(raw.get("CERTIF_ANIO_ACTUAL"))));
    out.insert("saldo_ejecutar".to_string(), json!(safe_float(raw.get("SALDO_EJECUTAR"))));
    out
}
