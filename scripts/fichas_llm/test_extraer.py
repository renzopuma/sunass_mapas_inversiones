"""Pruebas de extraer.py (sin BD, sin red, sin API). Ejecutar desde la raiz del repo:
    pytest scripts/fichas_llm -q
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import extraer as X  # noqa: E402

ADMIN = [
    {"code": "01", "name": "AMAZONAS", "level": "DEPARTMENT"},
    {"code": "02", "name": "ANCASH", "level": "DEPARTMENT"},
    {"code": "0101", "name": "CHACHAPOYAS", "level": "PROVINCE"},
    {"code": "0201", "name": "HUARAZ", "level": "PROVINCE"},
    {"code": "010101", "name": "CHACHAPOYAS", "level": "DISTRICT"},
    {"code": "010102", "name": "MAGDALENA", "level": "DISTRICT"},
    {"code": "010103", "name": "BALSAS", "level": "DISTRICT"},
    {"code": "020101", "name": "HUARAZ", "level": "DISTRICT"},
    {"code": "020102", "name": "INDEPENDENCIA", "level": "DISTRICT"},
    {"code": "020199", "name": "BALSAS", "level": "DISTRICT"},  # nombre ambiguo a proposito
]
PADRON = [
    {"codigo": "100001", "nombre": "CHACHAPOYAS", "ubigeo": "010101"},
    {"codigo": "100002", "nombre": "LEVANTO", "ubigeo": "010101"},
    {"codigo": "100003", "nombre": "MAGDALENA", "ubigeo": "010102"},
    {"codigo": "100004", "nombre": "LA JOYA", "ubigeo": "010103"},
    {"codigo": "200001", "nombre": "SHILLA", "ubigeo": "020101"},
    {"codigo": "200002", "nombre": "CARHUAS", "ubigeo": "020102"},
]


def idx():
    return X.Indice(PADRON, ADMIN)


def fila(cui, ubigeo="010101", estado="ACTIVO", active=True, tipo="PROYECTO DE INVERSION", nombre="OBRA",
         alt="", fecha="2026-01-01 00:00:00", lat=None, lon=None, dep="AMAZONAS", pip=None, extra=None,
         funcion="SANEAMIENTO"):
    p = {"TIPO_INVERSION": tipo, "NOMBRE_INVERSION": nombre, "ALTERNATIVA": alt,
         "FECHA_REGISTRO": fecha, "ANIO_PROCESO": fecha[:4]}
    p.update(extra or {})
    return {"cui": cui, "estado": estado, "active": active, "scope_key": "x", "ubigeo": ubigeo,
            "latitud": lat, "longitud": lon, "nombre": nombre, "funcion": funcion, "departamento": dep,
            "provincia": "", "distrito": "", "p": p, "ubigeo_pip": pip}


def item_de(**kw):
    """Construye un item de cola a partir de una fila de universo."""
    cola, _, _ = X.construir_cola([fila("1", **kw)], idx())
    assert cola, "la fila de prueba debia entrar a la cola"
    return cola[0]


class ClienteFalso:
    def __init__(self, content=None):
        self.calls = 0
        self.content = content or json.dumps({"mencionados": [], "nivel": "D", "evidencia": "",
                                              "ubigeos_adicionales_citados": []})

    def chat(self, system, user):
        self.calls += 1
        return self.content, {"prompt_tokens": 1000, "prompt_cache_miss_tokens": 1000,
                              "prompt_cache_hit_tokens": 0, "completion_tokens": 50}


# ---------------------------------------------------------------- cola y estado

def test_cola_sin_prioridad_entre_tipos_y_activos_primero():
    universo = [
        fila("PI_ACT", tipo="PROYECTO DE INVERSION", fecha="2026-05-01 00:00:00"),
        fila("IOARR_ACT", tipo="INVERSIONES IOARR", fecha="2026-01-01 00:00:00"),
        fila("PI_NOACT", tipo="PIP MENOR (SNIP)", estado="CERRADO", active=True, fecha="2026-12-01 00:00:00"),
    ]
    cola, excl, _ = X.construir_cola(universo, idx())
    assert [it["cui"] for it in cola] == ["PI_ACT", "IOARR_ACT", "PI_NOACT"]
    assert excl == []


def test_cui_sin_ubicacion_va_a_excluidos_y_no_a_la_cola():
    universo = [fila("SIN", ubigeo="", lat=None, lon=None), fila("OK")]
    cola, excl, _ = X.construir_cola(universo, idx())
    assert [it["cui"] for it in cola] == ["OK"]
    assert excl[0]["cui"] == "SIN" and excl[0]["motivo"] == "sin_ubigeo_ni_coordenadas"


def test_ubigeo_01_es_invalido_y_se_usan_coordenadas():
    cola, excl, _ = X.construir_cola([fila("C", ubigeo="01", lat=-6.2, lon=-77.9, pip="010102")], idx())
    assert excl == []
    it = cola[0]
    assert it["ubigeo_invalido"] is True
    assert it["ubigeo_usado"] == "010102" and it["fuente_ubicacion"] == "coordenadas_pip"


def test_conflicto_ubicacion_se_marca_sin_resolver():
    cola, _, _ = X.construir_cola([fila("K", ubigeo="010101", lat=-6.2, lon=-77.9, pip="010102")], idx())
    it = cola[0]
    assert it["ubigeo_usado"] == "010101"          # no sobrescribe la ficha
    assert it["conflicto_ubicacion"] is True


def test_coordenadas_signo_cambiado_y_intercambiadas_se_clasifican():
    assert X.estado_coordenada(6.2, -77.9) == "signo_cambiado_lat"
    assert X.estado_coordenada(-6.2, 77.9) == "signo_cambiado_lon"
    assert X.estado_coordenada(-77.9, -6.2) == "intercambiadas"
    assert X.estado_coordenada(-6.2, -77.9) == "valida"
    assert X.estado_coordenada(0, 0) == "cero"


def test_dedup_prefiere_fila_activa():
    universo = [fila("D", active=False), fila("D", active=True)]
    cola, _, resumen = X.construir_cola(universo, idx())
    assert len(cola) == 1 and cola[0]["active"] is True
    assert resumen["duplicados_descartados"] == 1


# ---------------------------------------------------------------- normalizador y texto

def test_normalizador_separa_tipos_y_texto():
    assert X.tipo_norm_de("INVERSIONES IOARR") == "IOARR"
    assert X.tipo_norm_de("INTERVENCIONES IRI") == "IRI"
    assert X.tipo_norm_de("PIP MENOR (SNIP)") == "PI"
    assert X.tipo_norm_de("") == "XY"
    ioarr = item_de(tipo="INVERSIONES IOARR", nombre="REHABILITACION DE RESERVORIO", alt="TEXTO LARGO ALTERNATIVA")
    assert "ALTERNATIVA" not in ioarr["texto"] and "TEXTO LARGO" not in ioarr["texto"]
    pi = item_de(tipo="PROYECTO DE INVERSION", nombre="AMPLIACION", alt="CON LOCALIDAD XYZ")
    assert "CON LOCALIDAD XYZ" in pi["texto"]


def test_xy_texto_usa_nombre_pro_y_loc():
    it = item_de(tipo="", nombre="", extra={"NOMBRE_PRO": "AGUA PARA X", "NOMBRE_LOC": "LEVANTO"})
    assert it["texto"] == "AGUA PARA X | LEVANTO"


def test_alternativa_se_recorta():
    largo = "A" * (X.CAP_ALTERNATIVA + 500)
    it = item_de(tipo="PROYECTO DE INVERSION", nombre="N", alt=largo)
    assert len(it["texto"]) <= X.CAP_ALTERNATIVA + len("N. ")


# ---------------------------------------------------------------- conjunto de distritos

def test_distrito_unico_sin_citas():
    it = item_de(ubigeo="010101", alt="Agua para LEVANTO")
    assert [e["ubigeo"] for e in it["conjunto"]] == ["010101"]
    assert it["conjunto"][0]["procedencia"] == "ficha"


def test_dos_distritos_citados_generan_dos_filas_y_candidatos_de_ambos():
    it = item_de(ubigeo="010101", nombre="MEJORA EN EL DISTRITO DE MAGDALENA Y EL DISTRITO DE INDEPENDENCIA")
    ubs = {e["ubigeo"]: e["procedencia"] for e in it["conjunto"]}
    assert ubs == {"010101": "ficha", "010102": "texto", "020102": "texto"}
    filas = X.filas_cui_distrito(it, {"mencionados_detalle": []}, X.candidatos_de(it, idx()))
    assert len(filas) == 3
    assert all("usd" not in f for f in filas)  # el costo no se reparte entre distritos
    cands = {w["c"]["codigo"] for w in X.candidatos_de(it, idx())}
    assert {"100001", "100002", "100003", "200002"} <= cands


def test_nombre_ambiguo_marca_todas_las_coincidencias():
    it = item_de(ubigeo="010101", nombre="SISTEMA EN EL DISTRITO DE BALSAS")
    amb = [e for e in it["conjunto"] if e["ubigeo"] in ("010103", "020199")]
    assert {e["ubigeo"] for e in amb} == {"010103", "020199"}
    assert all(e["ambiguo"] for e in amb)


def test_provincial_sin_distritos_nombrados_es_alcance_potencial():
    it = item_de(ubigeo="020100", alt="Obra en la provincia")
    assert it["alcance"] == "provincia"
    assert {e["ubigeo"] for e in it["conjunto"]} == {"020101", "020102", "020199"}
    assert all(e["procedencia"] == "alcance_potencial" and e["potencial"] for e in it["conjunto"])


def test_provincial_con_distrito_nombrado_usa_solo_ese():
    it = item_de(ubigeo="020100", nombre="OBRA EN EL DISTRITO DE INDEPENDENCIA")
    assert {e["ubigeo"] for e in it["conjunto"]} == {"020102"}
    assert it["conjunto"][0]["procedencia"] == "texto" and not it["conjunto"][0]["potencial"]


def test_multidep_sin_localidad_nombrada_conjunto_vacio_y_sin_llamada():
    it = item_de(ubigeo="990000", dep="-MUL.DEP-", nombre="OBRA EN VARIOS DEPARTAMENTOS", alt="texto generico")
    assert it["alcance"] == "multidep"
    assert it["conjunto"] == []
    assert X.candidatos_de(it, idx()) == []


def test_multidep_solo_admite_localidades_citadas():
    it = item_de(ubigeo="990000", dep="-MUL.DEP-", nombre="OBRA", alt="SISTEMA EN EL DISTRITO DE MAGDALENA")
    cands = {w["c"]["codigo"] for w in X.candidatos_de(it, idx())}
    assert cands == {"100003"}  # CHACHAPOYAS y LEVANTO no se nombran: no entran


# ---------------------------------------------------------------- validacion

def test_ccpp_fuera_del_conjunto_nunca_se_imputa():
    it = item_de(ubigeo="010101", alt="Agua para LEVANTO")
    cands = X.candidatos_de(it, idx())
    assert {w["c"]["codigo"] for w in cands} == {"100001", "100002"}
    content = json.dumps({"mencionados": ["100003"], "nivel": "A", "evidencia": "MAGDALENA",
                          "ubigeos_adicionales_citados": []})
    v = X.validar_respuesta(it["texto"] + " MAGDALENA", [w["c"]["codigo"] for w in cands], content)
    assert v["mencionados"] == [] and v["codigos_fuera_candidatos"] == 1


def test_cita_no_literal_descarta_el_vinculo():
    v = X.validar_respuesta("obra en LEVANTO", ["100002"], json.dumps(
        {"mencionados": ["100002"], "nivel": "A", "evidencia": "NO ESTA EN EL TEXTO"}))
    assert v["mencionados"] == [] and v["cita_invalida"] is True


def test_metas_sin_cita_literal_se_descartan():
    v = X.validar_respuesta("instalacion de 300 conexiones", [], json.dumps(
        {"mencionados": [], "nivel": "D", "evidencia": "",
         "metas": {"conexiones_agua": {"valor": 300, "cita": "300 conexiones"},
                   "ubs": {"valor": 2, "cita": "dos UBS que no aparecen"}}}))
    assert "conexiones_agua" in v["metas"] and "ubs" not in v["metas"]
    assert v["metas_descartadas"] == 1


def test_nivel_derivado_de_mencionados():
    v = X.validar_respuesta("LEVANTO y LEVANTO", ["100002", "100001"], json.dumps(
        {"mencionados": ["100002", "100001"], "nivel": "A", "evidencia": "LEVANTO | CHACHAPOYAS"}))
    # "CHACHAPOYAS" no esta en el texto: la salida se descarta
    assert v["mencionados"] == [] and v["nivel"] != "A"


# ---------------------------------------------------------------- presupuesto y ejecucion

def test_tope_duro_impide_la_llamada():
    it = item_de(ubigeo="010101", alt="Agua para LEVANTO")
    cliente = ClienteFalso()
    pres = X.Presupuesto(tope=0.000001)
    with pytest.raises(X.TopeAlcanzado):
        X.procesar(it, idx(), cliente, pres, {})
    assert cliente.calls == 0


def test_costo_real_se_suma_una_vez():
    it = item_de(ubigeo="010101", alt="Agua para LEVANTO")
    cliente = ClienteFalso()
    pres = X.Presupuesto(tope=2.8)
    res, _ = X.procesar(it, idx(), cliente, pres, {})
    assert cliente.calls == 1
    assert abs(pres.gasto - res["usd"]) < 1e-12
    assert pres.reservado == pytest.approx(0.0, abs=1e-12)


def test_reanudacion_no_repite_cuis(tmp_path):
    universo = [fila("A1", alt="LEVANTO"), fila("A2", alt="SHILLA", ubigeo="020101"),
                fila("A3", alt="LA JOYA", ubigeo="010103")]
    cola, _, _ = X.construir_cola(universo, idx())
    cliente = ClienteFalso()
    X.ejecutar(cola, idx(), cliente, 2.8, limite=1, salida_dir=str(tmp_path))
    assert cliente.calls == 1  # solo una llamada con limite=1
    X.ejecutar(cola, idx(), cliente, 2.8, salida_dir=str(tmp_path))
    res = X.leer_jsonl(os.path.join(str(tmp_path), "resultados.jsonl"))
    assert sorted(r["cui"] for r in res) == ["A1", "A2", "A3"]
    llamadas_totales = cliente.calls
    X.ejecutar(cola, idx(), cliente, 2.8, salida_dir=str(tmp_path))
    assert cliente.calls == llamadas_totales  # ya no hay pendientes
    cd = X.leer_jsonl(os.path.join(str(tmp_path), "cui_distrito.jsonl"))
    assert len(cd) == sum(len(it["conjunto"]) for it in cola)


def test_tope_en_ejecucion_se_detiene_y_guarda_estado(tmp_path):
    universo = [fila(f"T{i}", alt="LEVANTO") for i in range(3)]
    cola, _, _ = X.construir_cola(universo, idx())
    estado = X.ejecutar(cola, idx(), ClienteFalso(), 0.000001, salida_dir=str(tmp_path))
    assert estado == "tope_alcanzado"
    est = json.load(open(os.path.join(str(tmp_path), "estado.json"), encoding="utf-8"))
    assert est["estado"] == "tope_alcanzado" and est["gasto_usd_acumulado"] <= 0.000001


def test_fase_dos_requiere_env_y_dry_run_no_llama(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(X, "cargar_datos", lambda: {"universo": [fila("Z1", alt="LEVANTO")],
                                                    "padron": PADRON, "admin": ADMIN})
    monkeypatch.setattr(X, "SALIDA", str(tmp_path))
    rc = X.main(["--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out
    with pytest.raises(X.ErrorConfig):
        X.main([])


def test_no_se_toca_la_clave_en_salida(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(X, "cargar_datos", lambda: {"universo": [fila("Z2", alt="LEVANTO")],
                                                    "padron": PADRON, "admin": ADMIN})
    monkeypatch.setattr(X, "SALIDA", str(tmp_path))
    X.main(["--dry-run"])
    assert "DEEPSEEK" not in capsys.readouterr().out


def test_nombre_ambiguo_que_es_la_ficha_no_agrega_otros_distritos():
    it = item_de(ubigeo="010103", nombre="SISTEMA EN EL DISTRITO DE BALSAS")
    assert {e["ubigeo"] for e in it["conjunto"]} == {"010103"}


def test_nombre_ambiguo_se_acota_por_provincia_citada():
    it = item_de(ubigeo="010101", nombre="SISTEMA EN LA PROVINCIA DE HUARAZ, DISTRITO DE BALSAS")
    ubs = {e["ubigeo"]: e for e in it["conjunto"]}
    assert "020199" in ubs and "010103" not in ubs
    assert ubs["020199"]["ambiguo"] is False


# ---------------------------------------------------------------- asignar_nodos
def test_asignar_nodos_prioridad_de_evidencia():
    import asignar_nodos as an

    ccpp_nodo = {"0101010001": ("A.1.1", "A.1"), "0101010002": ("A.1.2", "A.1"), "0102010001": (None, "B.1")}
    ubigeo_ccpp = {"010101": ["0101010001", "0101010002"], "010201": ["0102010001"]}

    class Loc:
        def __init__(self, tabla):
            self.tabla = tabla

        def buscar(self, lon, lat):
            return self.tabla.get((lon, lat))

    loc2, loc1 = Loc({(1, 1): "A.1.1"}), Loc({(5, 5): "B.1"})
    n2_a_n1 = {"A.1.1": "A.1", "A.1.2": "A.1"}
    valida = lambda lat, lon: "valida" if lat is not None else "vacia"

    def pedir(ficha, lat=None, lon=None):
        return an.asignar_proyecto(ficha, lat, lon, ccpp_nodo, ubigeo_ccpp, loc2, loc1, valida, n2_a_n1)

    # coordenada gana sobre CCPP en el mismo nodo; CCPP en otro nodo se une
    r = pedir({"mencionados": ["0101010001", "0101010002"]}, 1, 1)
    assert r[("A.1.1", "A.1")] == "coordenada" and r[("A.1.2", "A.1")] == "ccpp"
    # coordenada fuera de N2 pero dentro de un N1: solo N1
    assert pedir({}, 5, 5) == {(None, "B.1"): "coordenada"}
    # sin evidencia puntual: distrito (procedencia ficha), nunca el alcance potencial
    r = pedir({"ubigeos_beneficiados": [{"ubigeo": "010101", "procedencia": "ficha"}]})
    assert set(r.values()) == {"distrito"} and len(r) == 2
    assert pedir({"ubigeos_beneficiados": [{"ubigeo": "010201", "procedencia": "alcance_potencial", "potencial": True}]}) == {}
