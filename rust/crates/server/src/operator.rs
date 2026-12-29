use regex::Regex;
pub use rust_olmoearth::common::normalize as norm_text;
use serde_json::{json, Map, Value};
use std::sync::LazyLock;

pub struct EpsEntry {
    pub eps: &'static str,
    pub dept: &'static str,
    pub provs: &'static [&'static str],
    pub dists: &'static [&'static str],
    pub full_name: &'static str,
}

pub const EPS_DIRECTORY: &[EpsEntry] = &[
    EpsEntry { eps: "SEDAPAL S.A.", dept: "LIMA", provs: &["LIMA"], dists: &[], full_name: "Servicio de Agua Potable y Alcantarillado de Lima (SEDAPAL S.A.)" },
    EpsEntry { eps: "SEDAPAL S.A.", dept: "CALLAO", provs: &["CALLAO"], dists: &[], full_name: "Servicio de Agua Potable y Alcantarillado de Lima (SEDAPAL S.A.)" },
    EpsEntry { eps: "EPS Aguas de Lima Norte S.A.", dept: "LIMA", provs: &["HUAURA"], dists: &["HUACHO", "HUALMAY", "SANTA MARIA", "CARQUIN", "SAYAN", "VEGUETA", "CALETA DE CARQUIN"], full_name: "EPS Aguas de Lima Norte S.A." },
    EpsEntry { eps: "EPS Barranca S.A.", dept: "LIMA", provs: &["BARRANCA"], dists: &["BARRANCA", "PATIVILCA", "PARAMONGA", "SUPE", "SUPE PUERTO"], full_name: "EPS Barranca S.A." },
    EpsEntry { eps: "EMAPA Huaral S.A.", dept: "LIMA", provs: &["HUARAL"], dists: &["HUARAL"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Huaral (EMAPA Huaral S.A.)" },
    EpsEntry { eps: "EMAPA Chancay S.A.", dept: "LIMA", provs: &["HUARAL"], dists: &["CHANCAY"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Chancay (EMAPA Chancay S.A.)" },
    EpsEntry { eps: "EMAPA Cañete S.A.", dept: "LIMA", provs: &["CAÑETE", "CANETE"], dists: &["SAN VICENTE DE CAÑETE", "IMPERIAL", "NUEVO IMPERIAL", "QUILMANA", "SAN LUIS", "CERRO AZUL", "LUNAHUANA"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Cañete (EMAPA Cañete S.A.)" },
    EpsEntry { eps: "EMUSAP Chachapoyas S.A.", dept: "AMAZONAS", provs: &["CHACHAPOYAS"], dists: &["CHACHAPOYAS", "HUANCAS"], full_name: "Empresa Municipal de Servicios de Agua Potable y Alcantarillado de Chachapoyas (EMUSAP Chachapoyas S.A.)" },
    EpsEntry { eps: "EPSSMU S.A.", dept: "AMAZONAS", provs: &["UTCUBAMBA"], dists: &["BAGUA GRANDE", "CAJARURO"], full_name: "Empresa Prestadora de Servicios de Saneamiento Municipal Utcubamba (EPSSMU S.A.)" },
    EpsEntry { eps: "EMAPAB S.A.", dept: "AMAZONAS", provs: &["BAGUA"], dists: &["BAGUA", "LA PECA"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Bagua (EMAPAB S.A.)" },
    EpsEntry { eps: "SEDA Chimbote S.A.", dept: "ANCASH", provs: &["SANTA", "CASMA", "HUARMEY"], dists: &["CHIMBOTE", "NUEVO CHIMBOTE", "CASMA", "HUARMEY", "COISHCO", "SANTA"], full_name: "Empresa de Servicios de Saneamiento SEDA Chimbote S.A." },
    EpsEntry { eps: "EPS Chavín S.A.", dept: "ANCASH", provs: &["HUARAZ", "CARHUAZ"], dists: &["HUARAZ", "INDEPENDENCIA", "CARHUAZ"], full_name: "Empresa Prestadora de Servicios de Saneamiento Chavín S.A." },
    EpsEntry { eps: "EMUSAP Abancay S.A.", dept: "APURIMAC", provs: &["ABANCAY"], dists: &["ABANCAY", "TAMBURCO"], full_name: "Empresa Municipal de Servicios de Agua Potable y Alcantarillado de Abancay (EMUSAP Abancay S.A.)" },
    EpsEntry { eps: "EPS Chanka S.R.L.", dept: "APURIMAC", provs: &["ANDAHUAYLAS"], dists: &["ANDAHUAYLAS", "TALAVERA", "SAN JERONIMO"], full_name: "Empresa Prestadora de Servicios de Saneamiento Chanka S.R.L." },
    EpsEntry { eps: "SEDAPAR S.A.", dept: "AREQUIPA", provs: &["AREQUIPA", "CAMANA", "ISLAY", "CAYLLOMA"], dists: &[], full_name: "Servicio de Agua Potable y Alcantarillado de Arequipa (SEDAPAR S.A.)" },
    EpsEntry { eps: "SEDA Ayacucho S.A.", dept: "AYACUCHO", provs: &["HUAMANGA", "HUANTA"], dists: &["AYACUCHO", "SAN JUAN BAUTISTA", "CARMEN ALTO", "JESUS NAZARENO", "HUANTA"], full_name: "Empresa Prestadora de Servicios de Saneamiento SEDA Ayacucho S.A." },
    EpsEntry { eps: "SEDACAJ S.A.", dept: "CAJAMARCA", provs: &["CAJAMARCA", "CONTUMAZA", "SAN PABLO", "SAN MIGUEL"], dists: &["CAJAMARCA", "LOS BAÑOS DEL INCA", "BAÑOS DEL INCA", "CONTUMAZA", "SAN PABLO", "SAN MIGUEL"], full_name: "Empresa Prestadora de Servicios de Saneamiento SEDACAJ S.A." },
    EpsEntry { eps: "EPS Marañón S.A.", dept: "CAJAMARCA", provs: &["JAEN"], dists: &["JAEN", "BELLAVISTA"], full_name: "Empresa Prestadora de Servicios de Saneamiento Marañón S.A." },
    EpsEntry { eps: "EPS Seda Cusco S.A.", dept: "CUSCO", provs: &["CUSCO", "ANTA", "CALCA", "QUISPICANCHI"], dists: &["CUSCO", "SANTIAGO", "WANCHAQ", "SAN SEBASTIAN", "SAN JERONIMO"], full_name: "Empresa Prestadora de Servicios de Saneamiento Seda Cusco S.A." },
    EpsEntry { eps: "EPS Urubamba S.A.", dept: "CUSCO", provs: &["URUBAMBA"], dists: &["URUBAMBA", "OLLANTAYTAMBO"], full_name: "EPS Municipal Urubamba S.A." },
    EpsEntry { eps: "EMAPAT S.A. (Quillabamba)", dept: "CUSCO", provs: &["LA CONVENCION"], dists: &["SANTA ANA", "QUILLABAMBA"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Quillabamba / La Convención (EMAPAT S.A.)" },
    EpsEntry { eps: "EMAPA Huancavelica S.A.", dept: "HUANCAVELICA", provs: &["HUANCAVELICA"], dists: &["HUANCAVELICA", "ASCENSION"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Huancavelica (EMAPA Huancavelica S.A.)" },
    EpsEntry { eps: "SEDA Huánuco S.A.", dept: "HUANUCO", provs: &["HUANUCO", "LEONCIO PRADO"], dists: &["HUANUCO", "AMARILIS", "PILLCO MARCA", "RUPA-RUPA", "TINGO MARIA"], full_name: "Empresa de Servicios de Agua Potable y Alcantarillado de Huánuco (SEDA Huánuco S.A.)" },
    EpsEntry { eps: "EMAPICA S.A.", dept: "ICA", provs: &["ICA"], dists: &["ICA", "PARCONA", "LA TINGUIÑA", "SUBTANJALLA", "LOS AQUIJES", "SALAS"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Ica (EMAPICA S.A.)" },
    EpsEntry { eps: "SEMAPACH S.A.", dept: "ICA", provs: &["CHINCHA"], dists: &["CHINCHA ALTA", "PUEBLO NUEVO", "SUNAMPE", "GROCIO PRADO", "CHINCHA BAJA"], full_name: "Empresa Prestadora de Servicios SEMAPACH S.A." },
    EpsEntry { eps: "EMAPISCO S.A.", dept: "ICA", provs: &["PISCO"], dists: &["PISCO", "SAN ANDRES", "TUPAC AMARU INCA", "PARACAS"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Pisco (EMAPISCO S.A.)" },
    EpsEntry { eps: "EMAPAVIGS S.A.", dept: "ICA", provs: &["NASCA"], dists: &["NASCA", "VISTA ALEGRE"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado Virgen de Guadalupe (EMAPAVIGS S.A.)" },
    EpsEntry { eps: "SEDAM Huancayo S.A.", dept: "JUNIN", provs: &["HUANCAYO", "CHUPACA", "CONCEPCION"], dists: &["HUANCAYO", "EL TAMBO", "CHILCA", "CHUPACA", "CONCEPCION"], full_name: "Empresa de Servicios de Agua Potable y Alcantarillado Municipal de Huancayo (SEDAM Huancayo S.A.)" },
    EpsEntry { eps: "EPS Sierra Central S.A.", dept: "JUNIN", provs: &["TARMA", "JAUJA"], dists: &["TARMA", "JAUJA", "YAUYOS"], full_name: "Empresa Prestadora de Servicios Sierra Central S.A." },
    EpsEntry { eps: "EPS Selva Central S.A.", dept: "JUNIN", provs: &["CHANCHAMAYO", "SATIPO"], dists: &["CHANCHAMAYO", "LA MERCED", "SAN RAMON", "PICHANAQUI", "SATIPO"], full_name: "Empresa Prestadora de Servicios de Saneamiento Selva Central S.A." },
    EpsEntry { eps: "EPS Mantaro S.A.", dept: "JUNIN", provs: &["YAULI"], dists: &["LA OROYA", "SANTA ROSA DE SACCO"], full_name: "Empresa Prestadora de Servicios Mantaro S.A." },
    EpsEntry { eps: "SEDALIB S.A.", dept: "LA LIBERTAD", provs: &["TRUJILLO", "CHEPEN", "ASCOPE"], dists: &["TRUJILLO", "VICTOR LARCO HERRERA", "LA ESPERANZA", "EL PORVENIR", "FLORENCIA DE MORA", "MOCHE", "HUANCHACO", "SALAVERRY", "CHEPEN", "ASCOPE", "PAIJAN"], full_name: "Servicio de Agua Potable y Alcantarillado de La Libertad (SEDALIB S.A.)" },
    EpsEntry { eps: "EPSEL S.A.", dept: "LAMBAYEQUE", provs: &["CHICLAYO", "LAMBAYEQUE", "FERREÑAFE"], dists: &["CHICLAYO", "JOSE LEONARDO ORTIZ", "LA VICTORIA", "LAMBAYEQUE", "FERREÑAFE", "MONSEFU", "PIMENTEL"], full_name: "Empresa Prestadora de Servicios de Saneamiento de Lambayeque (EPSEL S.A.)" },
    EpsEntry { eps: "SEDALORETO S.A.", dept: "LORETO", provs: &["MAYNAS", "ALTO AMAZONAS", "REQUENA"], dists: &["IQUITOS", "PUNCHANA", "BELEN", "SAN JUAN BAUTISTA", "YURIMAGUAS", "REQUENA"], full_name: "Empresa Prestadora de Servicios de Saneamiento de Loreto (SEDALORETO S.A.)" },
    EpsEntry { eps: "EMAPAT S.A.", dept: "MADRE DE DIOS", provs: &["TAMBOPATA"], dists: &["TAMBOPATA", "LABERINTO"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Tambopata (EMAPAT S.A.)" },
    EpsEntry { eps: "EPS Moquegua S.A.", dept: "MOQUEGUA", provs: &["MARISCAL NIETO"], dists: &["MOQUEGUA", "SAMEGUA"], full_name: "Empresa Prestadora de Servicios de Saneamiento Moquegua S.A." },
    EpsEntry { eps: "EPS Ilo S.A.", dept: "MOQUEGUA", provs: &["ILO"], dists: &["ILO", "PACOCHA", "EL ALGARROBAL"], full_name: "Empresa Prestadora de Servicios de Saneamiento Ilo S.A." },
    EpsEntry { eps: "EMAPA Pasco S.A.", dept: "PASCO", provs: &["PASCO"], dists: &["CHAUPIMARCA", "YANACANCHA", "SIMON BOLIVAR"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Pasco (EMAPA Pasco S.A.)" },
    EpsEntry { eps: "EPS Grau S.A.", dept: "PIURA", provs: &["PIURA", "SULLANA", "TALARA", "PAITA", "MORROPON"], dists: &["PIURA", "CASTILLA", "VEINTISEIS DE OCTUBRE", "CATACAOS", "SULLANA", "BELLAVISTA", "PARIÑAS", "TALARA", "PAITA", "CHULUCANAS"], full_name: "Empresa Prestadora de Servicios de Saneamiento Grau S.A. (EPS Grau)" },
    EpsEntry { eps: "EMSAPUNO S.A.", dept: "PUNO", provs: &["PUNO"], dists: &["PUNO", "PAUCARCOLLA"], full_name: "Empresa Municipal de Saneamiento Ambiental de Puno (EMSAPUNO S.A.)" },
    EpsEntry { eps: "SEDA Juliaca S.A.", dept: "PUNO", provs: &["SAN ROMAN"], dists: &["JULIACA", "SAN MIGUEL", "CARACOTO"], full_name: "Empresa de Servicios de Agua Potable y Alcantarillado de Juliaca (SEDA Juliaca S.A.)" },
    EpsEntry { eps: "EMAPAT S.A. (Ayaviri)", dept: "PUNO", provs: &["MELGAR"], dists: &["AYAVIRI"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Tambopata/Ayaviri (EMAPAT S.A.)" },
    EpsEntry { eps: "EMAPAB S.A. (Ilave)", dept: "PUNO", provs: &["EL COLLAO"], dists: &["ILAVE"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Ilave (EMAPAB S.A.)" },
    EpsEntry { eps: "EMAPA San Martín S.A.", dept: "SAN MARTIN", provs: &["SAN MARTIN", "BELLAVISTA", "LAMAS", "PICOTA", "EL DORADO"], dists: &["TARAPOTO", "MORALES", "BANDA DE SHILCAYO", "BELLAVISTA", "LAMAS", "PICOTA", "SAN JOSE DE SISA"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de San Martín (EMAPA San Martín S.A.)" },
    EpsEntry { eps: "EPS Moyobamba S.A.", dept: "SAN MARTIN", provs: &["MOYOBAMBA"], dists: &["MOYOBAMBA", "CALZADA", "SORITOR"], full_name: "Empresa Prestadora de Servicios de Saneamiento Moyobamba S.A." },
    EpsEntry { eps: "EPS Rioja S.A.", dept: "SAN MARTIN", provs: &["RIOJA"], dists: &["RIOJA", "NUEVA CAJAMARCA"], full_name: "Empresa Prestadora de Servicios de Saneamiento Rioja S.A." },
    EpsEntry { eps: "EPS Tacna S.A.", dept: "TACNA", provs: &["TACNA"], dists: &["TACNA", "ALTO DE LA ALIANZA", "CIUDAD NUEVA", "CORONEL GREGORIO ALBARRACIN LANCHIPA", "POCOLLAY"], full_name: "Empresa Prestadora de Servicios de Saneamiento Tacna S.A." },
    EpsEntry { eps: "Agua Tumbes (OTASS / EPS Tumbes)", dept: "TUMBES", provs: &["TUMBES", "ZARUMILLA", "CONTRALMIRANTE VILLAR"], dists: &[], full_name: "Unidad Ejecutora 002: Servicios de Saneamiento Tumbes (Agua Tumbes - OTASS)" },
    EpsEntry { eps: "EMAPACOP S.A.", dept: "UCAYALI", provs: &["CORONEL PORTILLO"], dists: &["CALLERIA", "YARINACOCHA", "MANANTAY"], full_name: "Empresa Municipal de Agua Potable y Alcantarillado de Coronel Portillo (EMAPACOP S.A.)" },
];

pub fn norm_unit_name(s: &str) -> String {
    let base = norm_text(&s.replace('_', " "));
    base.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn title_case(s: &str) -> String {
    s.trim()
        .split_whitespace()
        .map(|w| {
            let mut chars = w.chars();
            match chars.next() {
                None => String::new(),
                Some(first) => {
                    let up: String = first.to_uppercase().collect();
                    let rest: String = chars.as_str().to_lowercase();
                    format!("{up}{rest}")
                }
            }
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn match_eps(dept_norm: &str, prov_norm: &str, dist_norm: &str) -> Option<&'static EpsEntry> {
    if dept_norm.is_empty() {
        return None;
    }
    for item in EPS_DIRECTORY {
        if norm_text(item.dept) == dept_norm {
            let prov_ok = item.provs.is_empty()
                || (!prov_norm.is_empty() && item.provs.iter().any(|p| norm_text(p) == prov_norm));
            if prov_ok {
                let dist_ok = item.dists.is_empty()
                    || (!dist_norm.is_empty() && item.dists.iter().any(|d| norm_text(d) == dist_norm));
                if dist_ok {
                    return Some(item);
                }
            }
        }
    }
    None
}

static RE_GN: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"MINISTERIO|PRESIDENCIA|AUTORIDAD NACIONAL|INSTITUTO NACIONAL|PNSU|PNSR|MVCS").unwrap()
});
static RE_GR: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"GOBIERNO REGIONAL|REGION\s+[A-ZÁÉÍÓÚÑ]+").unwrap());
static RE_MUNI: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"MUNICIPALIDAD").unwrap());
static RE_EPS_ENTITY: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\b(EPS|SEDAPAL|SEDALIB|SEDA\b|EMAPA\w*|EMUSAP\w*|EMSAP\w*|AGUAS DE LIMA NORTE|EMAPAVIGS|EMAPAT|EMAPACOP|EPSSMU|OTASS)\b").unwrap()
});
static RE_RURAL_MENTION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\b(CASER[IÍ]O|ANEXO|CCPP|CENTRO POBLADO|SECTOR RURAL|UBS|LETRINA|COMUNIDAD|AYLLU)\b").unwrap()
});
static RE_EPS_WORD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\b(EPS|EMAPA\w*|SEDAP\w*|SEDALIB|SEDA|EMSAP\w*|EMUSAP\w*|OTASS)\b").unwrap()
});
static RE_UGM: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\bUGM\b|\bUTM\b|UNIDAD DE GESTI[OÓ]N MUNICIPAL|GESTION MUNICIPAL DIRECTA").unwrap()
});
static RE_ATM: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\bATM\b|[AÁ]REA T[EÉ]CNICA MUNICIPAL|AREA TECNICA MUNICIPAL").unwrap()
});
static RE_JASS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\bJASS\b|JUNTA ADMINISTRADORA|COMIT[EÉ] DE AGUA|ORGANIZACI[OÓ]N COMUNAL|GESTI[OÓ]N COMUNAL").unwrap()
});
static RE_MP: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"MUNICIPALIDAD\s+PROVINCIAL").unwrap());

fn raw_str<'a>(raw: &'a Map<String, Value>, keys: &[&str]) -> &'a str {
    for k in keys {
        if let Some(Value::String(s)) = raw.get(*k) {
            let t = s.trim();
            if !t.is_empty() {
                return t;
            }
        }
    }
    ""
}

pub fn detect_operator(
    entidad: &str,
    nombre: &str,
    descripcion: &str,
    departamento: &str,
    provincia: &str,
    distrito: &str,
    nivel: &str,
    raw: &Map<String, Value>,
) -> Value {
    let dept = if departamento.is_empty() {
        raw_str(raw, &["DEPARTAMENTO", "DPTO"])
    } else {
        departamento
    };
    let prov = if provincia.is_empty() {
        raw_str(raw, &["PROVINCIA", "PROV"])
    } else {
        provincia
    };
    let dist = if distrito.is_empty() {
        raw_str(raw, &["DISTRITO", "DIST"])
    } else {
        distrito
    };
    let nivel_up = if nivel.is_empty() {
        raw_str(raw, &["NIVEL"]).to_uppercase()
    } else {
        nivel.to_uppercase()
    };

    let subprograma = raw_str(raw, &["DES_SUB_PROGRAMA", "SUBPROGRAMA"]);
    let tipologia = raw_str(raw, &["DES_TIPOLOGIA", "des_tipologia"]);
    let servicio = raw_str(raw, &["des_servicio"]);
    let uei = raw_str(raw, &["DES_UNIDAD_UEI", "NOMBRE_UEI"]);
    let uf = raw_str(raw, &["DES_UNIDAD_UF", "NOMBRE_UF"]);
    let modalidad = raw_str(raw, &["MODAL_EJEC", "DES_MODALIDAD"]);
    let opmi = raw_str(raw, &["NOMBRE_OPMI", "des_opmi"]);

    let dept_norm = norm_text(dept);
    let prov_norm = norm_text(prov);
    let dist_norm = norm_text(dist);

    let full_text = format!(
        "{subprograma} {tipologia} {servicio} {entidad} {uei} {uf} {opmi} {nombre} {descripcion} {modalidad} {dist} {prov}"
    )
    .to_uppercase();

    let ent_up = entidad.to_uppercase();
    let (gob_nivel, gob_badge) = if nivel_up == "GN" || RE_GN.is_match(&ent_up) {
        ("Gobierno Nacional (GN)", "GN")
    } else if nivel_up == "GR" || RE_GR.is_match(&ent_up) {
        ("Gobierno Regional (GR)", "GR")
    } else if nivel_up == "GL" || RE_MUNI.is_match(&ent_up) {
        ("Gobierno Local (GL)", "GL")
    } else {
        let b = if nivel_up.is_empty() { "GL" } else { nivel_up.as_str() };
        ("Gobierno Local (GL)", b)
    };

    let entidad_ejecutora = if !uei.is_empty() {
        uei
    } else if !entidad.is_empty() {
        entidad
    } else if !uf.is_empty() {
        uf
    } else {
        "Entidad Pública Ejecutora"
    };

    let unidad_formuladora = if !uf.is_empty() {
        uf.to_string()
    } else if !entidad.is_empty() {
        format!("UF {entidad}")
    } else {
        "Unidad Formuladora MEF".to_string()
    };

    let dist_lbl = if dist.trim().is_empty() {
        "Local".to_string()
    } else {
        title_case(dist)
    };
    let prov_lbl = if prov.trim().is_empty() {
        String::new()
    } else {
        title_case(prov)
    };

    let matched_eps = match_eps(&dept_norm, &prov_norm, &dist_norm);
    let is_eps_entity = RE_EPS_ENTITY.is_match(&format!("{entidad} {uei} {uf}").to_uppercase());

    let is_mef_rural = subprograma.to_uppercase().contains("RURAL")
        || tipologia.to_uppercase().contains("RURAL")
        || servicio.to_uppercase().contains("RURAL")
        || uei.to_uppercase().contains("PNSR")
        || uei.to_uppercase().contains("PROGRAMA NACIONAL DE SANEAMIENTO RURAL");

    let is_mef_urban = subprograma.to_uppercase().contains("URBANO")
        || tipologia.to_uppercase().contains("URBANO")
        || servicio.to_uppercase().contains("URBANO")
        || uei.to_uppercase().contains("PNSU")
        || uei.to_uppercase().contains("PROGRAMA NACIONAL DE SANEAMIENTO URBANO")
        || is_eps_entity;

    let is_rural_mention = RE_RURAL_MENTION.is_match(&full_text);

    let subp_display = if !subprograma.is_empty() {
        subprograma
    } else if is_mef_rural {
        "0089: Saneamiento Rural"
    } else if is_mef_urban {
        "0088: Saneamiento Urbano"
    } else {
        "0090: Saneamiento General"
    };

    let tip_display = if !tipologia.is_empty() {
        tipologia
    } else if is_mef_rural {
        "Sistema de Saneamiento Rural"
    } else if is_mef_urban {
        "Sistema de Saneamiento Urbano"
    } else {
        "Saneamiento"
    };

    let serv_display = if !servicio.is_empty() {
        servicio
    } else if is_mef_rural {
        "Servicio de Agua Potable Rural"
    } else if is_mef_urban {
        "Servicio de Agua Potable Urbano"
    } else {
        "Servicios de Saneamiento"
    };

    let modalidad_display = if modalidad.is_empty() {
        "No declarada en ficha"
    } else {
        modalidad
    };

    if is_eps_entity
        || (is_mef_urban && matched_eps.is_some())
        || (!is_mef_rural
            && !is_rural_mention
            && matched_eps.is_some()
            && RE_EPS_WORD.is_match(&full_text))
    {
        let eps_name = match matched_eps {
            Some(m) => m.full_name,
            None if !is_eps_entity => "Empresa Prestadora de Servicios de Saneamiento (EPS)",
            None => if !uei.is_empty() { uei } else { entidad },
        };
        let eps_short = match matched_eps {
            Some(m) => m.eps,
            None if !is_eps_entity => "EPS Regulada",
            None => if !uei.is_empty() { uei } else { entidad },
        };
        return json!({
            "category": "EPS",
            "tipo_prestador": "EPS",
            "tipo_display": "EPS (Empresa Prestadora de Servicios de Saneamiento)",
            "nombre_prestador": eps_name,
            "operador_oym": eps_short,
            "ambito": "Ámbito Urbano Regulado por SUNASS (Subprograma MEF 0088)",
            "mecanismo_oym": "Tarifa regulada por SUNASS (Régimen Tarifario Urbano y Micromedición)",
            "supervision": "Superintendencia Nacional de Servicios de Saneamiento (SUNASS) / OTASS",
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "EPS",
            "label": eps_short,
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    if RE_UGM.is_match(&full_text) {
        return json!({
            "category": "UGM",
            "tipo_prestador": "UGM",
            "tipo_display": "UGM (Unidad de Gestión Municipal - Ficha MEF)",
            "nombre_prestador": format!("Unidad de Gestión Municipal (UGM) - M.D. {dist_lbl}"),
            "operador_oym": format!("UGM {dist_lbl}"),
            "ambito": "Pequeñas Ciudades / Gestión Directa Municipal",
            "mecanismo_oym": "Cuota / Tarifa por Administración Directa Municipal (D.L. 1280)",
            "supervision": format!("Municipalidad Distrital de {dist_lbl} y SUNASS"),
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "UGM",
            "label": format!("UGM {dist_lbl}"),
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    if RE_ATM.is_match(&full_text) {
        return json!({
            "category": "ATM",
            "tipo_prestador": "ATM",
            "tipo_display": "ATM (Área Técnica Municipal - Ficha MEF)",
            "nombre_prestador": format!("Área Técnica Municipal (ATM) - M.D. {dist_lbl}"),
            "operador_oym": format!("ATM {dist_lbl}"),
            "ambito": "Ámbito Rural / Asistencia Técnica Municipal",
            "mecanismo_oym": "Presupuesto Municipal Directo y Asistencia Técnica ATM",
            "supervision": format!("Municipalidad Distrital de {dist_lbl} y SUNASS"),
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "ATM",
            "label": format!("ATM {dist_lbl}"),
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    if is_mef_rural || is_rural_mention || RE_JASS.is_match(&full_text) {
        return json!({
            "category": "JASS",
            "tipo_prestador": "JASS",
            "tipo_display": "JASS (Prestador Rural - Ficha MEF)",
            "nombre_prestador": format!("JASS ({dist_lbl}) / Organización Comunal Rural"),
            "operador_oym": format!("JASS ({dist_lbl})"),
            "ambito": "Ámbito Rural (Población < 2,000 hab. - Subprograma MEF 0089)",
            "mecanismo_oym": "Cuota Familiar aprobada en Asamblea Comunal (Art. 73 D.L. 1280)",
            "supervision": format!("Área Técnica Municipal (ATM) de {dist_lbl} y SUNASS"),
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "JASS",
            "label": format!("JASS ({dist_lbl})"),
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    if is_mef_urban {
        return json!({
            "category": "UGM",
            "tipo_prestador": "UGM",
            "tipo_display": "UGM (Unidad de Gestión Municipal - Ficha MEF)",
            "nombre_prestador": format!("Unidad de Gestión Municipal (UGM) - M.D. {dist_lbl}"),
            "operador_oym": format!("UGM {dist_lbl}"),
            "ambito": "Pequeñas Ciudades / Gestión Directa Municipal (Subprograma MEF 0088)",
            "mecanismo_oym": "Tarifa / Cuota Municipal bajo regulación SUNASS",
            "supervision": format!("Municipalidad Distrital de {dist_lbl} y SUNASS"),
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "UGM",
            "label": format!("UGM {dist_lbl}"),
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    if RE_MP.is_match(&ent_up) {
        let lbl = if prov_lbl.is_empty() { &dist_lbl } else { &prov_lbl };
        return json!({
            "category": "MUNICIPAL_PROVINCIAL",
            "tipo_prestador": "MUNICIPALIDAD",
            "tipo_display": "Municipalidad Provincial (Gestión Directa - Ficha MEF)",
            "nombre_prestador": format!("Municipalidad Provincial de {lbl}"),
            "operador_oym": format!("M.P. {lbl}"),
            "ambito": "Gobierno Local (Gestión Provincial)",
            "mecanismo_oym": "Recursos Propios Municipales / Subvención Directa",
            "supervision": "SUNASS y DRVCS",
            "entidad_ejecutora": entidad_ejecutora,
            "unidad_formuladora": unidad_formuladora,
            "subprograma_mef": subp_display,
            "tipologia_mef": tip_display,
            "servicio_mef": serv_display,
            "modalidad_ejecucion": modalidad_display,
            "badge": "MP",
            "label": format!("M.P. {lbl}"),
            "gobierno_nivel": gob_nivel,
            "gobierno_badge": gob_badge,
            "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
        });
    }

    json!({
        "category": "MUNICIPAL_DISTRITAL",
        "tipo_prestador": "MUNICIPALIDAD",
        "tipo_display": "Municipalidad Distrital (Vía ATM / UGM - Ficha MEF)",
        "nombre_prestador": format!("Municipalidad Distrital de {dist_lbl} (Área Técnica Municipal)"),
        "operador_oym": format!("M.D. {dist_lbl}"),
        "ambito": "Gobierno Local (Prestación directa / Asistencia ATM)",
        "mecanismo_oym": "Fondos Municipales / Recursos Directos y Asistencia Técnica ATM",
        "supervision": "Área Técnica Municipal (ATM) y SUNASS",
        "entidad_ejecutora": entidad_ejecutora,
        "unidad_formuladora": unidad_formuladora,
        "subprograma_mef": subp_display,
        "tipologia_mef": tip_display,
        "servicio_mef": serv_display,
        "modalidad_ejecucion": modalidad_display,
        "badge": "MD",
        "label": format!("M.D. {dist_lbl}"),
        "gobierno_nivel": gob_nivel,
        "gobierno_badge": gob_badge,
        "fuente_oym": "Ficha Técnica Oficial Invierte.pe / MEF SSI",
    })
}

pub fn detect_operator_for_cp(
    cp_nombre: Option<&str>,
    poblacion: Option<i32>,
    dept_name: Option<&str>,
    prov_name: Option<&str>,
    dist_name: Option<&str>,
) -> Value {
    let dept_norm = dept_name.map(norm_text).unwrap_or_default();
    let prov_norm = prov_name.map(norm_text).unwrap_or_default();
    let dist_norm = dist_name.map(norm_text).unwrap_or_default();
    let pob = poblacion.unwrap_or(0);
    let cp_name = cp_nombre.filter(|s| !s.is_empty()).unwrap_or("Localidad");
    let dist_lbl = dist_name.filter(|s| !s.is_empty()).unwrap_or("la Jurisdicción");

    if let Some(eps) = match_eps(&dept_norm, &prov_norm, &dist_norm) {
        if pob > 2000 {
            return json!({
                "category": "EPS",
                "tipo_prestador": "EPS",
                "tipo_display": "EPS (Empresa Prestadora de Servicios de Saneamiento)",
                "nombre_prestador": eps.full_name,
                "operador_oym": eps.eps,
                "ambito": "Ámbito Urbano (Regulado por SUNASS)",
                "mecanismo_oym": "Tarifa regulada por SUNASS (Régimen Tarifario Urbano y Micromedición)",
                "supervision": "Superintendencia Nacional de Servicios de Saneamiento (SUNASS) / OTASS",
                "badge": "EPS",
                "label": eps.eps,
                "gobierno_nivel": "Gobierno Local / EPS",
                "gobierno_badge": "EPS",
            });
        }
    }

    json!({
        "category": "JASS",
        "tipo_prestador": "JASS",
        "tipo_display": "JASS (Organización Comunal Rural)",
        "nombre_prestador": format!("JASS {cp_name} (Comité de Saneamiento)"),
        "operador_oym": format!("JASS {cp_name}"),
        "ambito": "Ámbito Rural (Comunidad / Caserío)",
        "mecanismo_oym": "Cuota Familiar aprobada en Asamblea Comunal (Art. 73 D.L. 1280)",
        "supervision": format!("Área Técnica Municipal (ATM) de {dist_lbl} y SUNASS"),
        "badge": "JASS",
        "label": format!("JASS {cp_name}"),
        "gobierno_nivel": "Gobierno Local / JASS",
        "gobierno_badge": "JASS",
    })
}
