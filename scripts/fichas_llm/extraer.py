#!/usr/bin/env python3
"""Pipeline de extraccion de fichas de inversion (saneamiento) con DeepSeek.

Fase 1 (sin gasto): `--dry-run` no llama a la API. La fase 2 (`--env .env --tope 2.80`)
NO se ejecuta en esta fase.

Reglas vigentes (BRIEF.md, Enmiendas 1 y 2):
  - Universo: saneamiento B2 (funcion ILIKE / nombre ILIKE). Entran todos los TIPO_INVERSION.
  - Cola: primero todos los activos (active y ESTADO ACTIVO) de mas reciente a mas antiguo;
    despues los no activos, mas recientes primero. Sin prioridad entre tipos.
  - Ubicacion obligatoria: UBIGEO usable o coordenadas validas; si no, salida/excluidos.csv.
  - Conjunto de distritos por CUI (ubigeos_beneficiados) con procedencia: ficha | coordenadas |
    texto | alcance_potencial. Los CCPP solo se imputan dentro de ese conjunto.
  - Salidas por CUI x distrito en salida/cui_distrito.jsonl. El costo del CUI se cuenta una vez
    (solo en resultados.jsonl); no se reparte entre distritos.

Lectura: solo SELECT contra Postgres (contenedor water-monitor-db-1). Nunca escribe en la BD.
La clave DEEPSEEK_KEY se lee del archivo indicado con --env, solo se envia como
Authorization: Bearer y nunca se imprime ni se escribe en salida/.

Salidas en scripts/fichas_llm/salida/ (ignorada por git):
  excluidos.csv, cola.csv                         (siempre)
  resultados.jsonl, cui_distrito.jsonl, estado.json, cache.jsonl   (solo fase 2)
"""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from difflib import SequenceMatcher

HERE = os.path.dirname(os.path.abspath(__file__))
SALIDA = os.path.join(HERE, "salida")
CONTENEDOR_BD = "water-monitor-db-1"

PROMPT_VERSION = "fase1-v3"
MODELO = "deepseek-flash"  # id listado en api-docs.deepseek.com (sirve DeepSeek-V4.1-Flash-1017)
URL_API = "https://api.deepseek.com/chat/completions"
MAX_SALIDA = 900           # tope de tokens de salida (proyeccion dura)
SALIDA_ESPERADA = 120      # tokens de salida esperados (piloto: 80-104 por CUI)
CAP_ALTERNATIVA = 2700     # chars de ALTERNATIVA: p95 en la BD = 2627; p90 = 2003; p99 = 3412
CANDIDATOS_MAX = 150       # si hay mas candidatos se preselecciona (top 60)
PRESELECCION = 60
TOPE_DEFAULT = 2.80

# Precios oficiales (pagina zh-cn de DeepSeek, consultada 2026-11-05), CNY por 1M tokens, PICO.
# Se usa el precio pico (el mas caro) como peor caso. La pagina no publica fecha efectiva.
PRECIOS_FUENTE = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing (consultada 2026-11-05)"
PRECIO_CNY_POR_M = {"hit": 0.04, "miss": 2.0, "out": 8.0}
CNY_POR_USD = 7.0  # SUPUESTO no verificado: tipo de cambio CNY por USD
PRECIO_USD_TOKEN = {k: v / CNY_POR_USD / 1e6 for k, v in PRECIO_CNY_POR_M.items()}

# Proveedores (ambos con DeepSeek V4.1 Flash y razonamiento APAGADO). Precio de Fireworks NO verificado:
# se usa un valor pesimista en USD por 1M tokens; el gasto real se mide con usage de cada respuesta.
PROVEEDORES = {
    "deepseek": {"modelo": "deepseek-flash", "url": "https://api.deepseek.com/chat/completions",
                 "clave": "DEEPSEEK_KEY", "think": {"thinking": {"type": "disabled"}}, "usd_m": None},
    "fireworks": {"modelo": "accounts/fireworks/models/deepseek-v4p1-flash",
                  "url": "https://api.fireworks.ai/inference/v1/chat/completions",
                  "clave": "FIRE_KEY", "think": {"reasoning_effort": "none"},
                  "usd_m": {"hit": 0.30, "miss": 0.60, "out": 1.80}},
    # OpenRouter: modelo barato (USD/1M: entrada 0.045, cache 0.018, salida 0.5); se usa 3x como precio pesimista
    "openrouter": {"modelo": "deepseek/deepseek-v4.1-flash", "url": "https://openrouter.ai/api/v1/chat/completions",
                   "clave": "OPEN_KEY", "think": {"reasoning": {"enabled": False}, "provider": {"sort": "price"}},
                   "usd_m": {"hit": 0.054, "miss": 0.135, "out": 1.5}},
}
PROVEEDOR = {"nombre": "deepseek"}


def configurar_proveedor(nombre):
    global MODELO, URL_API, PRECIO_USD_TOKEN
    cfg = PROVEEDORES[nombre]
    PROVEEDOR["nombre"] = nombre
    MODELO, URL_API = cfg["modelo"], cfg["url"]
    if cfg["usd_m"]:
        PRECIO_USD_TOKEN = {k: v / 1e6 for k, v in cfg["usd_m"].items()}
    return cfg


CHARS_POR_TOKEN = 3.5  # estimacion conservadora para espanol; se calibra en la fase 2

ALCANCE_TEXTO = {
    "distrito": "un distrito (la ficha registra un solo UBIGEO de distrito)",
    "provincia": "una provincia (ambito provincial: la ficha no especifica distritos)",
    "departamento": "un departamento (ambito departamental: la ficha no especifica provincias ni distritos)",
    "multidep": "varios departamentos; la ficha no dice cuales. Solo cuentan las localidades que el texto nombra",
}

TIPO_MAP = {
    "PROYECTO DE INVERSION": "PI", "PIP MAYOR (SNIP)": "PI", "PIP MENOR (SNIP)": "PI",
    "PROGRAMA DE INVERSION": "PI", "PROGRAMA (SNIP)": "PI", "PROYECTO LAUDOS": "PI",
    "PROYECTO SANEAMIENTO": "PI", "INVERSIONES IOARR": "IOARR", "INTERVENCIONES IRI": "IRI",
    "": "XY",
}

# Rango de procedencia: menor = mas firme. Si un distrito llega por varias vias, gana el menor.
RANK = {"ficha": 0, "coordenadas": 0, "texto": 1, "alcance_potencial": 3}

PALABRA_NIVEL = {
    "DISTRITO": "DISTRICT", "DISTRITOS": "DISTRICT", "DISTRITAL": "DISTRICT",
    "PROVINCIA": "PROVINCE", "PROVINCIAS": "PROVINCE", "PROVINCIAL": "PROVINCE",
    "DEPARTAMENTO": "DEPARTMENT", "DEPARTAMENTOS": "DEPARTMENT",
}
RELLENO = {"DE", "DEL", "LA", "LOS", "LAS", "EL"}
CONJUNCIONES = {"Y", "E", "O"}


class ErrorConfig(Exception):
    pass


class TopeAlcanzado(Exception):
    pass


# ---------------------------------------------------------------- texto, coordenadas, ubigeo

def norm(s):
    """Mayusculas, sin acentos, solo alfanumerico separado por espacios."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", s)).strip()


def variantes_nombre(nombre):
    base = re.sub(r"\(.*?\)", " ", nombre or "")
    return {v for v in (norm(nombre), norm(base)) if len(v) >= 4}


def estado_coordenada(lat, lon):
    """Clasifica un par (latitud, longitud). No corrige: solo reporta."""
    if lat is None or lon is None:
        return "vacia"
    if lat == 0 and lon == 0:
        return "cero"
    if -19 <= lat <= 0.5 and -82 <= lon <= -68:
        return "valida"
    if -19 <= -lat <= 0.5 and -82 <= lon <= -68:
        return "signo_cambiado_lat"
    if -19 <= lat <= 0.5 and -82 <= -lon <= -68:
        return "signo_cambiado_lon"
    if -19 <= lon <= 0.5 and -82 <= lat <= -68:
        return "intercambiadas"
    return "fuera_peru"


def clasificar_alcance(ubigeo, departamento, deps_validos):
    """Devuelve (alcance, ubigeo_util). alcance None si el UBIGEO no sirve.

    `-MUL.DEP-` manda sobre el UBIGEO (la BD guarda 990000 o 99 para esos casos)."""
    if "MUL.DEP" in (departamento or "").upper():
        return "multidep", None
    u = (ubigeo or "").strip()
    if not re.fullmatch(r"\d{6}", u) or u == "000000" or u[:2] not in deps_validos:
        return None, None
    if u[2:] == "0000":
        return "departamento", u
    if u[4:] == "00":
        return "provincia", u
    return "distrito", u


def tokens_est(s):
    return math.ceil(len(s or "") / CHARS_POR_TOKEN)


# ---------------------------------------------------------------- acceso a datos (solo SELECT)

def psql_json(consulta):
    """Ejecuta un SELECT en el contenedor de Postgres y devuelve una lista de dicts."""
    if not consulta.lstrip().upper().startswith("SELECT"):
        raise ErrorConfig("Solo se permiten consultas SELECT")
    r = subprocess.run(
        ["docker", "exec", CONTENEDOR_BD, "psql", "-U", "water_monitor", "-d", "water_monitor",
         "-At", "-c", consulta],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if r.returncode != 0:
        raise ErrorConfig("psql fallo: " + r.stderr[:500])
    return [json.loads(linea) for linea in r.stdout.splitlines() if linea.strip()]


Q_UNIVERSO = """
SELECT row_to_json(x)::text FROM (
  SELECT p.codigo_inversion AS cui, p.estado, p.active, p.scope_key, p.ubigeo,
         p.latitud, p.longitud, p.nombre, p.funcion, p.departamento, p.provincia, p.distrito,
         p.raw_payload AS p,
         CASE WHEN p.latitud BETWEEN -19 AND 0.5 AND p.longitud BETWEEN -82 AND -68
                   AND NOT (p.latitud = 0 AND p.longitud = 0)
              THEN (SELECT a.code FROM core_administrativeunit a
                    WHERE a.level = 'DISTRICT'
                      AND ST_Intersects(a.geometry, ST_SetSRID(ST_MakePoint(p.longitud, p.latitud), 4326))
                    LIMIT 1)
         END AS ubigeo_pip
  FROM core_investmentproject p
  WHERE p.funcion ILIKE '%SANEAMIENTO%' OR p.nombre ILIKE '%SANEAMIENTO%' OR p.nombre ILIKE '%AGUA POTABLE%'
) x
"""
Q_PADRON = ("SELECT row_to_json(x)::text FROM (SELECT codigo_inei AS codigo, nombre, ubigeo, poblacion "
            "FROM core_centropoblado) x")
Q_ADMIN = "SELECT row_to_json(x)::text FROM (SELECT code, name, level FROM core_administrativeunit) x"


def cargar_datos():
    return {"universo": psql_json(Q_UNIVERSO), "padron": psql_json(Q_PADRON), "admin": psql_json(Q_ADMIN)}


# ---------------------------------------------------------------- indices

class Indice:
    def __init__(self, padron, admin):
        self.por_ubigeo = defaultdict(list)
        self.por_codigo = {}
        self.por_nombre = defaultdict(list)
        for c in padron:
            c = dict(c)
            c["codigo"] = str(c["codigo"])
            c["poblacion"] = c.get("poblacion") or 0
            c["nombre_norm"] = norm(c["nombre"])
            self.por_ubigeo[c["ubigeo"]].append(c)
            self.por_codigo[c["codigo"]] = c
            for v in variantes_nombre(c["nombre"]):
                self.por_nombre[v].append(c)
        self.nombre_nivel = {"DISTRICT": defaultdict(list), "PROVINCE": defaultdict(list), "DEPARTMENT": defaultdict(list)}
        self.nombre_distrito = {}
        self.dist_p4, self.dist_p2 = defaultdict(list), defaultdict(list)
        for a in admin:
            if a["level"] in self.nombre_nivel:
                self.nombre_nivel[a["level"]][norm(a["name"])].append(a["code"])
            if a["level"] == "DISTRICT":
                self.nombre_distrito[a["code"]] = a["name"]
                self.dist_p4[a["code"][:4]].append(a["code"])
                self.dist_p2[a["code"][:2]].append(a["code"])
        self.deps = {a["code"] for a in admin if a["level"] == "DEPARTMENT"}

    def distritos_de(self, nivel, codigo):
        if nivel == "DISTRICT":
            return [codigo] if codigo in self.nombre_distrito else []
        if nivel == "PROVINCE":
            return list(self.dist_p4.get(codigo, []))
        return list(self.dist_p2.get(codigo, []))

    def ccpp_en_texto(self, texto_norm):
        toks = texto_norm.split()
        hallados = {}
        for n in range(1, 11):
            for i in range(0, len(toks) - n + 1):
                for c in self.por_nombre.get(" ".join(toks[i:i + n]), []):
                    hallados[c["codigo"]] = c
        return list(hallados.values())

    def escanear_citas(self, texto):
        """Nombres de distrito/provincia/departamento citados con su palabra clave (DISTRITO DE X, PROVINCIAS X Y Z).

        Resuelve contra el nombre normalizado de core_administrativeunit. Nombre ambiguo = varios codigos."""
        citas = []
        for seg in re.split(r"[,;.()\n]", texto or ""):
            toks = norm(seg).split()
            for i, t in enumerate(toks):
                if t not in PALABRA_NIVEL:
                    continue
                nivel = PALABRA_NIVEL[t]
                j = i + 1
                while j < len(toks):
                    while j < len(toks) and toks[j] in RELLENO:
                        j += 1
                    hallado = None
                    for n in range(min(5, len(toks) - j), 0, -1):
                        nombre = " ".join(toks[j:j + n])
                        if len(nombre) >= 4 and nombre in self.nombre_nivel[nivel]:
                            hallado = (n, nombre)
                            break
                    if not hallado:
                        break
                    n, nombre = hallado
                    citas.append({"nivel": nivel, "nombre": nombre,
                                  "codigos": list(self.nombre_nivel[nivel][nombre]), "cita": seg.strip()})
                    j += n
                    if j < len(toks) and toks[j] in CONJUNCIONES:
                        j += 1
                        continue
                    break
        return citas


def preseleccionar(texto_norm, candidatos, n=PRESELECCION):
    """Top n por coincidencia de palabra completa y, si no, similitud difflib de ventanas de palabras."""
    toks = texto_norm.split()
    tokset = set(toks)
    puntajes = []
    for c in candidatos:
        nm = c["nombre_norm"]
        nt = nm.split()
        if not nt:
            continue
        if re.search(r"(?<![A-Z0-9])" + re.escape(nm) + r"(?![A-Z0-9])", texto_norm):
            s = 1.0 + min(len(nm), 40) / 1000.0
        elif nt[0] in tokset:
            k = len(nt)
            s = 0.0
            for i, t in enumerate(toks):
                if t == nt[0] and i + k <= len(toks):
                    s = max(s, SequenceMatcher(None, nm, " ".join(toks[i:i + k])).ratio())
        else:
            continue
        if s > 0:
            puntajes.append((-s, c["codigo"], c))
    puntajes.sort(key=lambda t: (t[0], t[1]))
    return [c for _, _, c in puntajes[:n]]


# ---------------------------------------------------------------- conjunto de distritos por CUI

def conjunto_ubigeos(item, idx):
    """Distritos potencialmente beneficiados del CUI, con procedencia (Enmienda 2 §B).

    - ficha: distrito de la ficha (o coordenadas, si la ficha no tenia UBIGEO valido).
    - texto: distrito citado (palabra clave + nombre). Nombre ambiguo = todos los codigos, ambiguo=True.
      Un ambito citado (provincia/departamento) se expande a sus distritos solo si el texto no nombra distritos.
    - alcance_potencial: ficha provincial/departamental sin distritos nombrados en el texto: todos sus distritos.
    - multidep: solo los distritos que el texto nombra.
    """
    alc, ub, texto = item["alcance"], item["ubigeo_usado"], item["texto"]
    ent = {}

    def add(u, proc, ambiguo=False, cita="", potencial=False):
        prev = ent.get(u)
        if prev is None or RANK[proc] < RANK[prev["procedencia"]]:
            amb = ambiguo or (prev["ambiguo"] if prev else False)
            ent[u] = {"ubigeo": u, "procedencia": proc, "ambiguo": amb, "cita": cita, "potencial": potencial}
        else:
            prev["ambiguo"] = prev["ambiguo"] or ambiguo

    if alc == "distrito" and ub:
        add(ub, "coordenadas" if item.get("fuente_ubicacion") == "coordenadas_pip" else "ficha")
    ficha_pref = {"distrito": ub, "provincia": (ub or "")[:4], "departamento": (ub or "")[:2]}.get(alc)

    citas = idx.escanear_citas(texto)
    dist_texto, ambitos = [], []
    ambitos = [c for c in citas if c["nivel"] != "DISTRICT"]
    provincias_txt = [k for c in ambitos if c["nivel"] == "PROVINCE" for k in c["codigos"]]
    deptos_txt = [k for c in ambitos if c["nivel"] == "DEPARTMENT" for k in c["codigos"]]
    ficha_nom = norm(idx.nombre_distrito.get(ub, "")) if alc == "distrito" else None
    for c in citas:
        if c["nivel"] != "DISTRICT":
            continue
        if ficha_nom and c["nombre"] == ficha_nom:
            continue  # el nombre citado es el propio distrito de la ficha: no es un distrito adicional
        codigos = list(c["codigos"])
        if len(codigos) > 1:  # ambiguo: se acota por provincia o departamento citados en el mismo texto
            acotados = [k for k in codigos if any(k[:4] == p for p in provincias_txt)
                        or any(k[:2] == d for d in deptos_txt)]
            if acotados:
                codigos = acotados
        amb = len(codigos) > 1
        for code in codigos:
            if alc == "distrito" and code == ub:
                continue
            dist_texto.append((code, amb, c["cita"]))
    for code, amb, cita in dist_texto:
        add(code, "texto", amb, cita)
    if not dist_texto:
        for c in ambitos:
            for code in c["codigos"]:
                if ficha_pref and ficha_pref.startswith(code):
                    continue  # el ambito citado ya contiene la ficha
                for d in idx.distritos_de(c["nivel"], code):
                    add(d, "texto", len(c["codigos"]) > 1, c["cita"], potencial=True)
        if alc in ("provincia", "departamento"):
            nivel = "PROVINCE" if alc == "provincia" else "DEPARTMENT"
            for d in idx.distritos_de(nivel, ficha_pref):
                add(d, "alcance_potencial", potencial=True)
    return sorted(ent.values(), key=lambda e: (RANK[e["procedencia"]], e["ubigeo"]))


# ---------------------------------------------------------------- ubicacion y construccion de la cola

def resolver_ubicacion(fila, deps):
    lat, lon = fila.get("latitud"), fila.get("longitud")
    cstat = estado_coordenada(lat, lon)
    coord_ok = cstat == "valida"
    pip = fila.get("ubigeo_pip") if coord_ok else None
    alcance, ub = clasificar_alcance(fila.get("ubigeo"), fila.get("departamento"), deps)
    es_mul = "MUL.DEP" in (fila.get("departamento") or "").upper()
    res = {"coord_estado": cstat, "ubigeo_pip": pip, "alcance": alcance, "ubigeo_usado": ub,
           "fuente_ubicacion": None, "conflicto_ubicacion": False, "motivo_exclusion": None,
           "ubigeo_invalido": bool(fila.get("ubigeo")) and alcance is None and not es_mul}
    if alcance == "multidep":
        res["fuente_ubicacion"] = "ambas" if (coord_ok and pip) else "ubigeo_ficha"
        return res
    if alcance is not None:
        if coord_ok and pip:
            res["fuente_ubicacion"] = "ambas"
            res["conflicto_ubicacion"] = not conjunto_contiene(pip, alcance, ub)
        else:
            res["fuente_ubicacion"] = "ubigeo_ficha"
        return res
    if coord_ok and pip:
        res["alcance"], res["ubigeo_usado"], res["fuente_ubicacion"] = "distrito", pip, "coordenadas_pip"
        return res
    if coord_ok:
        res["motivo_exclusion"] = "coordenadas_validas_sin_distrito_pip"
    elif cstat == "vacia":
        res["motivo_exclusion"] = "sin_ubigeo_ni_coordenadas"
    elif cstat == "cero":
        res["motivo_exclusion"] = "coordenadas_cero_sin_ubigeo"
    else:
        res["motivo_exclusion"] = "coordenadas_" + cstat + "_sin_ubigeo"
    return res


def conjunto_contiene(pip, alcance, ub):
    if alcance == "distrito":
        return pip == ub
    if alcance == "provincia":
        return pip[:4] == ub[:4]
    return pip[:2] == ub[:2]


def tipo_norm_de(tipo_inv):
    return TIPO_MAP.get((tipo_inv or "").strip(), "OTRO")


def construir_texto(p, tipo, nombre):
    """PI: NOMBRE_INVERSION + ALTERNATIVA recortada. IOARR/IRI: solo nombre. XY: NOMBRE_PRO + NOMBRE_LOC."""
    if tipo == "XY":
        partes = [(p.get("NOMBRE_PRO") or "").strip(), (p.get("NOMBRE_LOC") or "").strip()]
        return " | ".join(x for x in partes if x) or (nombre or "")
    base = (p.get("NOMBRE_INVERSION") or nombre or "").strip()
    if tipo in ("PI", "OTRO"):
        alt = (p.get("ALTERNATIVA") or "").strip()[:CAP_ALTERNATIVA]
        return (base + ". " + alt).strip() if alt else base
    return base


def construir_cola(universo, idx):
    """Devuelve (cola, excluidos, resumen). Dedup por CUI (fila activa preferida)."""
    por_cui = {}
    for f in universo:
        cui = str(f["cui"])
        previa = por_cui.get(cui)
        if previa is None or (f["active"] and not previa["active"]):
            por_cui[cui] = f
    activos, no_activos, excluidos = [], [], []
    for cui, f in por_cui.items():
        p = f.get("p") or {}
        tipo_inv = (p.get("TIPO_INVERSION") or "").strip()
        tipo = tipo_norm_de(tipo_inv)
        ub_res = resolver_ubicacion(f, idx.deps)
        base = {
            "cui": cui, "estado": f["estado"], "active": bool(f["active"]),
            "grupo": "activo" if (f["estado"] == "ACTIVO" and f["active"]) else "no_activo",
            "funcion_ficha": f.get("funcion") or "", "tipo_inversion": tipo_inv, "tipo_norm": tipo,
            "nombre": f.get("nombre") or "", "departamento": f.get("departamento") or "",
            "provincia": f.get("provincia") or "", "distrito_ficha": f.get("distrito") or "",
            "ubigeo_ficha": f.get("ubigeo") or "", "latitud": f.get("latitud"), "longitud": f.get("longitud"),
            "fecha_registro": p.get("FECHA_REGISTRO") or "", "anio_proceso": p.get("ANIO_PROCESO") or "",
            "uei": p.get("NOMBRE_UEI", ""), "uep": p.get("NOMBRE_UEP", ""), "sec_ejec": p.get("SEC_EJEC", ""),
            "uf": p.get("NOMBRE_UF", ""), "opmi": p.get("NOMBRE_OPMI", ""),
            "num_habitantes_benef": p.get("NUM_HABITANTES_BENEF", ""),
            "modalidad": p.get("DES_MODALIDAD", ""), "situacion": p.get("SITUACION", ""),
            **{k: v for k, v in ub_res.items() if k != "motivo_exclusion"},
        }
        if ub_res["motivo_exclusion"]:
            excluidos.append({**base, "motivo": ub_res["motivo_exclusion"]})
            continue
        base["texto"] = construir_texto(p, tipo, f.get("nombre"))
        base["conjunto"] = conjunto_ubigeos(base, idx)
        base["ccpp_id_directo"] = None
        if tipo == "XY" and p.get("ID_CCPP") is not None:
            cod = str(p.get("ID_CCPP")).strip()
            c = idx.por_codigo.get(cod)
            if c and c["ubigeo"] in {e["ubigeo"] for e in base["conjunto"]}:
                base["ccpp_id_directo"] = cod
        (activos if base["grupo"] == "activo" else no_activos).append(base)

    # Enmienda 2: sin prioridad entre tipos; activos primero, luego no activos; mas reciente primero.
    for lista in (activos, no_activos):
        lista.sort(key=lambda it: (it["fecha_registro"], it["anio_proceso"]), reverse=True)
    cola = activos + no_activos
    for i, it in enumerate(cola, 1):
        it["orden"] = i
    resumen = {"filas_universo": len(universo), "cui_unicos": len(por_cui),
               "duplicados_descartados": len(universo) - len(por_cui),
               "en_cola": len(cola), "excluidos": len(excluidos)}
    return cola, excluidos, resumen


# ---------------------------------------------------------------- candidatos y prompts

def candidatos_de(item, idx):
    """CCPP de todos los distritos del conjunto. Si pasan de 150: top 60 por distrito citado y top 60 global."""
    texto_norm = norm(item["texto"])
    pool = {}
    for e in item["conjunto"]:
        for c in idx.por_ubigeo.get(e["ubigeo"], []):
            pool.setdefault(c["codigo"], {"c": c, "ubigeo_ccpp": e["ubigeo"], "procedencia": e["procedencia"],
                                          "ambiguo": e["ambiguo"], "potencial": e["potencial"]})
    cod = item.get("ccpp_id_directo")
    if cod and cod not in pool:
        c = idx.por_codigo[cod]
        e = next(x for x in item["conjunto"] if x["ubigeo"] == c["ubigeo"])
        pool[cod] = {"c": c, "ubigeo_ccpp": e["ubigeo"], "procedencia": e["procedencia"],
                     "ambiguo": e["ambiguo"], "potencial": e["potencial"]}
    lista = list(pool.values())
    if len(lista) > CANDIDATOS_MAX:
        explicitos = [w for w in lista if w["procedencia"] == "texto" and not w["potencial"]]
        resto = [w for w in lista if not (w["procedencia"] == "texto" and not w["potencial"])]

        def seleccionar(ws, n_max):
            if len(ws) <= n_max:
                return ws
            sel = {c["codigo"] for c in preseleccionar(texto_norm, [w["c"] for w in ws], PRESELECCION)}
            return [w for w in ws if w["c"]["codigo"] in sel]

        por_ub = defaultdict(list)
        for w in explicitos:
            por_ub[w["ubigeo_ccpp"]].append(w)
        lista = []
        for ws in por_ub.values():
            lista += seleccionar(ws, CANDIDATOS_MAX)
        lista += seleccionar(resto, CANDIDATOS_MAX)
    return sorted(lista, key=lambda w: (w["ubigeo_ccpp"], w["c"]["codigo"]))


SYSTEM_BASE = (
    "Eres un analista de inversiones publicas de saneamiento en Peru. Recibes el texto de una inversion, "
    "los distritos que su ficha permite considerar y una lista cerrada de centros poblados (CCPP) con codigo.\n"
    "Tarea: decidir que CCPP de la lista menciona EXPLICITAMENTE el texto como localidad de la obra "
    "(por su nombre, tolerando variantes ortograficas menores). Calles, urbanizaciones, AA.HH. y sectores "
    "que no estan en la lista NO cuentan. No adivines por cercania ni por tamano: si el texto no nombra "
    "ningun CCPP de la lista, devuelve lista vacia. Los CCPP marcados [potencial] no los nombra el texto: "
    "solo elige uno si el texto lo nombra.\n"
    "Si el texto cita distritos, provincias o departamentos, listalos en ubigeos_adicionales_citados con su cita literal.\n"
    "Responde SOLO con un objeto JSON, sin texto adicional, con las claves:\n"
    '{"mencionados": [codigos de la lista], "nivel": "A|B|C|D", '
    '"evidencia": "cita(s) LITERAL(es) del texto que nombran los CCPP, separadas por \' | \'; vacio si no hay", '
    '"localidades_no_padron": ["nombres de localidades citadas que no estan en la lista"], '
    '"ubigeos_adicionales_citados": [{"nombre": "...", "tipo": "distrito|provincia|departamento", "cita": "cita LITERAL"}], '
    '"metas": {"conexiones_agua": null, "conexiones_alcantarillado": null, "ubs": null, "km_redes": null, '
    '"reservorios_m3": null, "plantas_tratamiento": null}, '
    '"tipo_obra": "agua potable|alcantarillado|tratamiento|drenaje pluvial|otro", '
    '"ambito": "rural|urbano|mixto|indeterminado"}\n'
    "En metas, cada valor no nulo es {\"valor\": numero, \"cita\": \"cita LITERAL\"} y solo si el texto da la cifra; "
    "si no figura, null.\n"
    "Niveles: A = nombra exactamente un CCPP de la lista; B = nombra dos o mas; "
    "C = no nombra ninguno pero describe una zona dentro del ambito (calle, AA.HH., sector, ciudad no listada); "
    "D = el texto no da informacion de localidad (generico)."
)

ADENDA_TIPO = {
    "PI": "El texto incluye la alternativa tecnica: puede describir sistemas que atienden varias localidades.",
    "IOARR": ("El texto es corto y describe la mejora o rehabilitacion de un activo existente; suele referirse a una "
              "sola localidad. Si no nombra una localidad de la lista, nivel D y lista vacia."),
    "IRI": ("El texto es corto y describe la intervencion sobre un activo existente; suele referirse a una sola "
            "localidad. Si no nombra una localidad de la lista, nivel D y lista vacia."),
    "XY": "El texto proviene de una capa de puntos del MEF (nombre del proyecto y localidad).",
    "OTRO": "",
}


def construir_prompts(item, cands, idx):
    system = SYSTEM_BASE
    if ADENDA_TIPO.get(item["tipo_norm"]):
        system += "\n" + ADENDA_TIPO[item["tipo_norm"]]
    distritos = "; ".join(
        f"{e['ubigeo']} {idx.nombre_distrito.get(e['ubigeo'], '')} [{e['procedencia']}"
        f"{', potencial' if e['potencial'] else ''}{', ambiguo' if e['ambiguo'] else ''}]"
        for e in item["conjunto"]) or "(ninguno)"
    lista = "\n".join(
        f"{w['c']['codigo']} | {w['c']['nombre']} | {idx.nombre_distrito.get(w['ubigeo_ccpp'], '')} ({w['ubigeo_ccpp']})"
        f"{' [potencial]' if w['potencial'] else ''}" for w in cands) or "(lista vacia)"
    # orden pensado para el cache de prefijo: primero lo que se repite entre fichas (candidatos), al final lo propio
    user = (f"Candidatos (codigo | nombre | distrito (ubigeo)):\n{lista}\n\n"
            f"Tipo de inversion: {item['tipo_norm']}. Ambito de la ficha: {ALCANCE_TEXTO[item['alcance']]}. "
            f"Distritos del conjunto (ubigeo nombre [procedencia]): {distritos}.\n"
            f'Texto de la inversion:\n"""\n{item["texto"]}\n"""\n\nDevuelve el JSON.')
    return system, user


def clave_cache(modelo, system, user):
    return hashlib.sha256((PROMPT_VERSION + "|" + modelo + "|" + system + "|" + user).encode("utf-8")).hexdigest()


def costo_usd(pt_hit, pt_miss, ct):
    return pt_hit * PRECIO_USD_TOKEN["hit"] + pt_miss * PRECIO_USD_TOKEN["miss"] + ct * PRECIO_USD_TOKEN["out"]


def proyeccion_usd(system, user):
    """Coste maximo de una llamada: entrada estimada a precio de fallo de cache + MAX_SALIDA."""
    return tokens_est(system + user) * PRECIO_USD_TOKEN["miss"] + MAX_SALIDA * PRECIO_USD_TOKEN["out"]


# ---------------------------------------------------------------- validacion de la respuesta

def parsear_json(content):
    try:
        o = json.loads(content or "")
    except Exception:
        m = re.search(r"\{.*\}", content or "", re.DOTALL)
        try:
            o = json.loads(m.group(0)) if m else None
        except Exception:
            o = None
    return o if isinstance(o, dict) else None


def validar_respuesta(texto, candidatos_codigos, content):
    """Valida JSON, codigos (solo candidatos), citas literales y metas. Devuelve dict."""
    res = {"json_ok": False, "mencionados": [], "nivel": "D", "evidencia": "", "localidades_no_padron": [],
           "ubigeos_adicionales_citados": [], "metas": {}, "tipo_obra": None, "ambito": None,
           "codigos_fuera_candidatos": 0, "cita_invalida": False, "descartado": False,
           "metas_descartadas": 0, "adicionales_descartados": 0}
    o = parsear_json(content)
    if o is None:
        res["descartado"] = True
        return res
    res["json_ok"] = True
    tn = norm(texto)
    ev = o.get("evidencia") or ""
    if isinstance(ev, list):
        ev = " | ".join(str(x) for x in ev)
    ev = str(ev)
    res["evidencia"] = ev
    res["tipo_obra"], res["ambito"] = o.get("tipo_obra"), o.get("ambito")

    candset = {str(c) for c in candidatos_codigos}
    ment = o.get("mencionados") or []
    ment = [str(x).strip() for x in ment] if isinstance(ment, list) else []
    ok = [c for c in ment if c in candset]
    res["codigos_fuera_candidatos"] = len(ment) - len(ok)
    frags = [norm(x) for x in ev.split("|") if norm(x)]
    if ok and (not frags or any(f not in tn for f in frags)):
        res["cita_invalida"], res["descartado"] = True, True
        ok = []
    res["mencionados"] = sorted(set(ok))

    llm_nivel = str(o.get("nivel") or "").strip()[:1].upper()
    if res["mencionados"]:
        res["nivel"] = "A" if len(res["mencionados"]) == 1 else "B"
    else:
        res["nivel"] = "D" if llm_nivel in ("D", "") else "C"

    loc = o.get("localidades_no_padron") or []
    res["localidades_no_padron"] = [str(x) for x in loc if isinstance(x, str) and norm(x) and norm(x) in tn] \
        if isinstance(loc, list) else []

    metas_in = o.get("metas") if isinstance(o.get("metas"), dict) else {}
    for k in ("conexiones_agua", "conexiones_alcantarillado", "ubs", "km_redes", "reservorios_m3", "plantas_tratamiento"):
        v = metas_in.get(k)
        cita = str(v.get("cita", "")) if isinstance(v, dict) else ""
        if isinstance(v, dict) and isinstance(v.get("valor"), (int, float)) and norm(cita) and norm(cita) in tn:
            res["metas"][k] = {"valor": v["valor"], "cita": cita}
        elif v not in (None, {}):
            res["metas_descartadas"] += 1

    adic = o.get("ubigeos_adicionales_citados") or []
    for a in adic if isinstance(adic, list) else []:
        if not isinstance(a, dict):
            res["adicionales_descartados"] += 1
            continue
        nombre, tipo, cita = str(a.get("nombre") or ""), str(a.get("tipo") or ""), str(a.get("cita") or "")
        if tipo in ("distrito", "provincia", "departamento") and norm(nombre) and norm(cita) and norm(cita) in tn:
            res["ubigeos_adicionales_citados"].append({"nombre": nombre, "tipo": tipo, "cita": cita})
        else:
            res["adicionales_descartados"] += 1
    return res


# ---------------------------------------------------------------- cliente y presupuesto

class Presupuesto:
    """Tope duro: reserva la proyeccion antes de cada llamada y la libera con el uso real."""

    def __init__(self, tope, gasto_inicial=0.0):
        self.tope = float(tope)
        self.gasto = float(gasto_inicial)
        self.reservado = 0.0
        self.lock = threading.Lock()

    def reservar(self, usd):
        with self.lock:
            if self.gasto + self.reservado + usd > self.tope:
                raise TopeAlcanzado(f"gasto {self.gasto:.4f} + reservado {self.reservado:.4f} + {usd:.4f} > tope {self.tope:.2f}")
            self.reservado += usd

    def liberar(self, reservado, real):
        with self.lock:
            self.reservado -= reservado
            self.gasto += real


def leer_clave(ruta_env, var="DEEPSEEK_KEY"):
    """Lee la variable `var` del archivo indicado. No imprime ni muestra el valor."""
    try:
        with open(ruta_env, encoding="utf-8") as f:
            for linea in f:
                if linea.startswith(var + "="):
                    valor = linea.split("=", 1)[1].strip().strip('"').strip("'")
                    if valor:
                        return valor
    except OSError as ex:
        raise ErrorConfig(f"no se pudo leer el archivo de entorno: {type(ex).__name__}")
    raise ErrorConfig(var + " ausente en el archivo de entorno")


class ClienteDeepSeek:
    """Cliente HTTP directo a DeepSeek. Reintenta 429/5xx y errores de red; no reintenta otros 4xx."""

    def __init__(self, clave, url=URL_API, sleep=time.sleep, max_intentos=5):
        self.clave, self.url, self.sleep, self.max_intentos = clave, url, sleep, max_intentos

    def chat(self, system, user):
        cuerpo = {
            "model": MODELO, "temperature": 0, "max_tokens": MAX_SALIDA,
            "response_format": {"type": "json_object"},
            **PROVEEDORES[PROVEEDOR["nombre"]]["think"],
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        cabeceras = {"Authorization": "Bearer " + self.clave, "Content-Type": "application/json"}
        ultimo = None
        for intento in range(self.max_intentos):
            try:
                req = urllib.request.Request(self.url, json.dumps(cuerpo).encode("utf-8"), cabeceras)
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                content = data["choices"][0]["message"].get("content") or ""
                return content, data.get("usage", {})
            except urllib.error.HTTPError as ex:
                msg = ex.read().decode("utf-8", "ignore")[:300].replace(self.clave, "***")
                ultimo = f"HTTP {ex.code}: {msg}"
                if ex.code in (429, 500, 502, 503, 504):
                    self.sleep(min(2 ** intento, 40))
                    continue
                raise ErrorConfig(ultimo)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError) as ex:
                ultimo = type(ex).__name__
                self.sleep(min(2 ** intento, 40))
        raise ErrorConfig(f"reintentos agotados: {ultimo}")


# ---------------------------------------------------------------- procesamiento por CUI

def armar_resultado(item, cands, entries, validado, entrada, desde_cache, llamada, idx):
    mapa = {w["c"]["codigo"]: w for w in cands}
    detalle = []
    for cod in validado["mencionados"]:
        w = mapa[cod]
        detalle.append({"codigo": cod, "nombre": w["c"]["nombre"], "ubigeo_ccpp": w["ubigeo_ccpp"],
                        "procedencia": w["procedencia"], "potencial": w["potencial"], "ambiguo": w["ambiguo"]})
    ubs_set = {e["ubigeo"] for e in entries}
    fuera_conjunto = []
    for a in validado["ubigeos_adicionales_citados"]:
        nivel = {"distrito": "DISTRICT", "provincia": "PROVINCE", "departamento": "DEPARTMENT"}[a["tipo"]]
        cods = idx.nombre_nivel[nivel].get(norm(a["nombre"]), [])
        extra = [d for c in cods for d in idx.distritos_de(nivel, c) if d not in ubs_set]
        if extra:
            fuera_conjunto.append({"nombre": a["nombre"], "tipo": a["tipo"], "distritos_no_en_conjunto": extra[:50]})
    return {
        "cui": item["cui"], "orden": item["orden"], "grupo": item["grupo"], "estado": item["estado"],
        "funcion_ficha": item["funcion_ficha"], "tipo_norm": item["tipo_norm"],
        "tipo_inversion": item["tipo_inversion"], "alcance": item["alcance"],
        "ubigeo_ficha": item["ubigeo_ficha"], "fuente_ubicacion": item["fuente_ubicacion"],
        "conflicto_ubicacion": item["conflicto_ubicacion"], "ccpp_id_directo": item["ccpp_id_directo"],
        "ubigeos_beneficiados": [{k: e[k] for k in ("ubigeo", "procedencia", "ambiguo", "potencial", "cita")} for e in entries],
        "candidatos_n": len(cands), "llamada_api": llamada,
        "mencionados": validado["mencionados"], "mencionados_detalle": detalle, "nivel": validado["nivel"],
        "evidencia": validado["evidencia"], "localidades_no_padron": validado["localidades_no_padron"],
        "tipo_obra": validado["tipo_obra"], "ambito": validado["ambito"], "metas": validado["metas"],
        "ubigeos_adicionales_citados": validado["ubigeos_adicionales_citados"],
        "citas_llm_fuera_del_conjunto": fuera_conjunto,
        "codigos_fuera_candidatos": validado["codigos_fuera_candidatos"],
        "cita_invalida": validado["cita_invalida"], "descartado": validado["descartado"],
        "json_ok": validado["json_ok"],
        "pt": entrada["pt"] if entrada else 0, "ct": entrada["ct"] if entrada else 0,
        "usd": entrada["usd"] if entrada else 0.0, "cache_hit": desde_cache,
        "campos_ficha": {k: item[k] for k in ("uei", "uep", "sec_ejec", "uf", "opmi", "num_habitantes_benef",
                                              "modalidad", "situacion")},
        "prompt_version": PROMPT_VERSION, "modelo": MODELO,
    }


def filas_cui_distrito(item, resultado, cands):
    """Una fila por CUI y distrito del conjunto. El costo no se reparte: queda solo en resultados.jsonl."""
    filas = []
    for e in item["conjunto"]:
        filas.append({
            "cui": item["cui"], "ubigeo": e["ubigeo"], "procedencia": e["procedencia"], "ambiguo": e["ambiguo"],
            "potencial": e["potencial"], "cita": e["cita"], "tipo_norm": item["tipo_norm"], "alcance": item["alcance"],
            "candidatos_en_distrito": sum(1 for w in cands if w["ubigeo_ccpp"] == e["ubigeo"]),
            "mencionados_en_distrito": sum(1 for m in resultado["mencionados_detalle"] if m["ubigeo_ccpp"] == e["ubigeo"]),
        })
    return filas


def procesar(item, idx, cliente, presupuesto, cache, ruta_cache=None):
    entries = item["conjunto"]
    cands = candidatos_de(item, idx)
    if not cands:  # sin CCPP que imputar: no hay nada que elegir y no se gasta
        validado = validar_respuesta(item["texto"], [], "{}")
        return armar_resultado(item, cands, entries, validado, None, False, False, idx), cands
    system, user = construir_prompts(item, cands, idx)
    k = clave_cache(MODELO, system, user)
    if k in cache:
        entrada, desde_cache = cache[k], True
    else:
        reserva = proyeccion_usd(system, user)
        presupuesto.reservar(reserva)
        try:
            content, usage = cliente.chat(system, user)
        except Exception:
            presupuesto.liberar(reserva, 0.0)
            raise
        pt = int(usage.get("prompt_tokens") or 0)
        hit = int(usage.get("prompt_cache_hit_tokens")
                  or (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        miss = usage.get("prompt_cache_miss_tokens")
        miss = int(miss) if miss is not None else pt - hit
        ct = int(usage.get("completion_tokens") or 0)
        usd = costo_usd(hit, miss, ct)
        presupuesto.liberar(reserva, usd)
        entrada = {"k": k, "content": content, "pt": pt, "hit": hit, "miss": miss, "ct": ct, "usd": usd}
        cache[k] = entrada
        desde_cache = False
        if ruta_cache:
            with LOCK_CACHE, open(ruta_cache, "a", encoding="utf-8") as f:
                f.write(json.dumps(entrada, ensure_ascii=False) + "\n")
    validado = validar_respuesta(item["texto"], [w["c"]["codigo"] for w in cands], entrada["content"])
    return armar_resultado(item, cands, entries, validado, entrada, desde_cache, True, idx), cands


LOCK_CACHE = threading.Lock()


def leer_jsonl(ruta):
    out = []
    if os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                if linea.strip():
                    try:
                        out.append(json.loads(linea))
                    except json.JSONDecodeError:
                        continue  # linea danada por una escritura interrumpida: se ignora
    return out


def escribir_estado(ruta, datos):
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def ejecutar(cola, idx, cliente, tope, limite=None, lote=40, workers=8, salida_dir=SALIDA):
    """Fase 2. Reanudable (omite CUI ya en resultados.jsonl). Tope duro en codigo."""
    os.makedirs(salida_dir, exist_ok=True)
    ruta_res = os.path.join(salida_dir, "resultados.jsonl")
    ruta_cd = os.path.join(salida_dir, "cui_distrito.jsonl")
    ruta_est = os.path.join(salida_dir, "estado.json")
    ruta_cache = os.path.join(salida_dir, "cache.jsonl")
    cache = {e["k"]: e for e in leer_jsonl(ruta_cache)}
    presupuesto = Presupuesto(tope, sum(e.get("usd", 0.0) for e in cache.values()))
    ya = {str(r["cui"]) for r in leer_jsonl(ruta_res)}
    pendientes = [it for it in cola if it["cui"] not in ya][:limite]
    errores, procesados, estado = [], len(ya), "en_curso"
    for ini in range(0, len(pendientes), lote):
        # dentro del lote se agrupan fichas del mismo tipo y distrito: comparten adenda y lista de candidatos
        # (prefijo del prompt), lo que sube los tokens de entrada servidos desde cache
        lote_items = sorted(pendientes[ini:ini + lote], key=lambda it: (
            it["tipo_norm"], it["conjunto"][0]["ubigeo"] if it["conjunto"] else "", it["orden"]))
        salida = [None] * len(lote_items)

        def tarea(j):
            try:
                salida[j] = procesar(lote_items[j], idx, cliente, presupuesto, cache, ruta_cache)
            except TopeAlcanzado:
                salida[j] = "TOPE"
            except Exception as ex:  # no se escribe: se reintentara al reanudar
                salida[j] = {"_error": True, "cui": lote_items[j]["cui"], "error": str(ex)[:300]}

        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(tarea, range(len(lote_items))))
        tope_en_lote = False
        with open(ruta_res, "a", encoding="utf-8") as fr, open(ruta_cd, "a", encoding="utf-8") as fc:
            for j, r in enumerate(salida):
                if r == "TOPE":
                    tope_en_lote = True
                elif isinstance(r, dict):
                    errores.append({"cui": r["cui"], "error": r["error"]})
                else:
                    resultado, cands = r
                    fr.write(json.dumps(resultado, ensure_ascii=False) + "\n")
                    for fila in filas_cui_distrito(lote_items[j], resultado, cands):
                        fc.write(json.dumps(fila, ensure_ascii=False) + "\n")
                    procesados += 1
        escribir_estado(ruta_est, {
            "procesados": procesados, "en_cola": len(cola), "gasto_usd_acumulado": round(presupuesto.gasto, 6),
            "reservado_usd": round(presupuesto.reservado, 6), "tope_usd": tope, "ultimo_cui": lote_items[-1]["cui"],
            "errores": errores[-50:], "n_errores": len(errores), "estado": "en_curso",
            "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        if tope_en_lote:
            estado = "tope_alcanzado"
            break
    if estado == "en_curso":
        estado = "completado" if procesados >= len(cola) else "pausado"
    escribir_estado(ruta_est, {
        "procesados": procesados, "en_cola": len(cola), "gasto_usd_acumulado": round(presupuesto.gasto, 6),
        "tope_usd": tope, "estado": estado, "errores": errores[-50:], "n_errores": len(errores),
        "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    return estado


# ---------------------------------------------------------------- dry-run y salidas

def escribir_csvs(cola, excluidos, salida_dir=SALIDA):
    os.makedirs(salida_dir, exist_ok=True)
    with open(os.path.join(salida_dir, "excluidos.csv"), "w", encoding="utf-8", newline="") as f:
        cols = ["cui", "estado", "active", "funcion_ficha", "tipo_norm", "motivo", "ubigeo_ficha",
                "latitud", "longitud", "coord_estado", "ubigeo_invalido", "nombre"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for e in excluidos:
            w.writerow(e)
    with open(os.path.join(salida_dir, "cola.csv"), "w", encoding="utf-8", newline="") as f:
        cols = ["orden", "cui", "grupo", "estado", "funcion_ficha", "tipo_norm", "alcance", "ubigeo_ficha",
                "fuente_ubicacion", "conflicto_ubicacion", "n_distritos_conjunto", "fecha_registro", "nombre"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for it in cola:
            w.writerow({**it, "n_distritos_conjunto": len(it["conjunto"])})


def dry_run(cola, excluidos, resumen, idx, n_prompts=5):
    out = []
    p = out.append
    p("=== DRY-RUN fase 1 (sin llamadas a la API) ===")
    p(f"Precios: {PRECIOS_FUENTE}. Pico CNY/1M: hit {PRECIO_CNY_POR_M['hit']}, miss {PRECIO_CNY_POR_M['miss']}, "
      f"salida {PRECIO_CNY_POR_M['out']}. Tipo de cambio SUPUESTO {CNY_POR_USD} CNY/USD (no verificado).")
    p(f"Tokens estimados = ceil(caracteres / {CHARS_POR_TOKEN}) (estimacion, no tokenizador). "
      f"Salida esperada {SALIDA_ESPERADA}; proyeccion dura {MAX_SALIDA}.")
    p(f"Modelo {MODELO}. Prompt {PROMPT_VERSION}. Recorte ALTERNATIVA {CAP_ALTERNATIVA} caracteres.")
    p("")
    p("-- Universo y cola --")
    for k, v in resumen.items():
        p(f"{k}: {v}")
    p(f"excluidos por motivo: {dict(Counter(e['motivo'] for e in excluidos))}")
    p(f"excluidos por tipo_norm: {dict(Counter(e['tipo_norm'] for e in excluidos))}")
    p(f"cola por grupo: {dict(Counter(it['grupo'] for it in cola))}")
    p(f"cola por tipo_norm: {dict(Counter(it['tipo_norm'] for it in cola))}")
    p(f"cola por alcance: {dict(Counter(it['alcance'] for it in cola))}")
    p(f"cola por fuente_ubicacion: {dict(Counter(it['fuente_ubicacion'] for it in cola))}")
    p(f"coordenadas (cola+excluidos): {dict(Counter(it['coord_estado'] for it in cola + excluidos))}")
    p(f"conflicto_ubicacion=true en cola: {sum(1 for it in cola if it['conflicto_ubicacion'])}")
    p(f"ubigeo_invalido (01/99 u otro) en cola+excluidos: {sum(1 for it in cola + excluidos if it['ubigeo_invalido'])}")
    p("")
    p("-- Conjunto de distritos por CUI (Enmienda 2) --")
    n_un = sum(1 for it in cola if it["alcance"] == "distrito" and len(it["conjunto"]) == 1)
    n_prov = sum(1 for it in cola if it["alcance"] == "provincia")
    n_dep = sum(1 for it in cola if it["alcance"] == "departamento")
    n_mul = sum(1 for it in cola if it["alcance"] == "multidep")
    p(f"alcance un solo distrito (sin distritos adicionales): {n_un}; provincial: {n_prov}; "
      f"departamental: {n_dep}; multidep: {n_mul}")
    cita_adic = [it for it in cola if any(e["procedencia"] == "texto" for e in it["conjunto"])]
    p(f"CUI que citan distritos/provincias/departamentos adicionales en el texto (patron): {len(cita_adic)}")
    p(f"CUI con alcance potencial (todos los distritos del ambito, sin distrito nombrado): "
      f"{sum(1 for it in cola if any(e['procedencia'] == 'alcance_potencial' for e in it['conjunto']))}")
    p(f"CUI con nombre de distrito ambiguo: {sum(1 for it in cola if any(e['ambiguo'] for e in it['conjunto']))}")
    filas_total = sum(len(it["conjunto"]) for it in cola)
    distritos_unicos = {e["ubigeo"] for it in cola for e in it["conjunto"]}
    p(f"filas CUI x distrito (cui_distrito.jsonl): {filas_total}; distritos distintos alcanzados: {len(distritos_unicos)}")
    p(f"filas adicionales al distrito de la ficha (texto + alcance_potencial): "
      f"{sum(1 for it in cola for e in it['conjunto'] if e['procedencia'] != 'ficha' and e['procedencia'] != 'coordenadas')}; "
      f"de ellas texto: {sum(1 for it in cola for e in it['conjunto'] if e['procedencia'] == 'texto')}, "
      f"alcance_potencial: {sum(1 for it in cola for e in it['conjunto'] if e['procedencia'] == 'alcance_potencial')}")
    p(f"conjuntos vacios (multidep sin localidad nombrada u otro): {sum(1 for it in cola if not it['conjunto'])}")
    p("")
    p("-- Candidatos, prompts y costo (una vez por CUI) --")
    filas = []
    for it in cola:
        cands = candidatos_de(it, idx)
        if not cands:
            filas.append({"it": it, "n_cand": 0, "t_in": 0, "c_esp": 0.0, "c_max": 0.0, "llama": False})
            continue
        s, u = construir_prompts(it, cands, idx)
        t_in = tokens_est(s + u)
        filas.append({"it": it, "n_cand": len(cands), "t_in": t_in,
                      "c_esp": t_in * PRECIO_USD_TOKEN["miss"] + SALIDA_ESPERADA * PRECIO_USD_TOKEN["out"],
                      "c_max": proyeccion_usd(s, u), "llama": True})
    llamadas = [f for f in filas if f["llama"]]
    p(f"CUI que requieren llamada (con al menos un candidato): {len(llamadas)}; sin llamada: {len(filas) - len(llamadas)}")
    longs = sorted(len(it["texto"]) for it in cola)

    def pct(xs, q):
        return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0
    p(f"longitud de texto (caracteres): p50 {pct(longs, .5)}, p90 {pct(longs, .9)}, p95 {pct(longs, .95)}, "
      f"max {longs[-1] if longs else 0}")
    p(f"CUI PI con ALTERNATIVA recortada a {CAP_ALTERNATIVA}: "
      f"{sum(1 for it in cola if it['tipo_norm'] == 'PI' and len(it['texto']) >= CAP_ALTERNATIVA)}")
    p(f"candidatos por CUI con llamada: max {max((f['n_cand'] for f in llamadas), default=0)}, "
      f"mediana {pct(sorted(f['n_cand'] for f in llamadas), .5)}")
    p("")
    p("-- Tokens y costo por tipo_norm y alcance (USD; precio pico; solo CUI con llamada) --")
    p(f"{'grupo':<26}{'n':>7}{'tok_in_prom':>13}{'USD/CUI esp':>14}{'USD/CUI max':>14}{'USD tot esp':>14}")
    for clave in ("tipo_norm", "alcance"):
        grupos = defaultdict(list)
        for f in llamadas:
            grupos[f["it"][clave]].append(f)
        for g in sorted(grupos):
            L = grupos[g]
            p(f"{clave + '=' + g:<26}{len(L):>7}{sum(x['t_in'] for x in L) / len(L):>13.0f}"
              f"{sum(x['c_esp'] for x in L) / len(L):>14.6f}{sum(x['c_max'] for x in L) / len(L):>14.6f}"
              f"{sum(x['c_esp'] for x in L):>14.4f}")
    total_esp = sum(f["c_esp"] for f in llamadas)
    total_max = sum(f["c_max"] for f in llamadas)
    p(f"TOTAL cola (CUI con llamada): esperado USD {total_esp:.4f}; peor caso USD {total_max:.4f}")
    p("")
    p("-- Cuantos CUI caben con USD 2,80 (orden de cola; costo contado una vez por CUI) --")
    for nombre_costo, clave_c in (("esperado", "c_esp"), ("peor caso", "c_max")):
        acum, n, por_tipo, por_alc = 0.0, 0, Counter(), Counter()
        for f in llamadas:
            if acum + f[clave_c] > TOPE_DEFAULT:
                break
            acum += f[clave_c]
            n += 1
            por_tipo[f["it"]["tipo_norm"]] += 1
            por_alc[f["it"]["alcance"]] += 1
        p(f"{nombre_costo}: {n} CUI, USD {acum:.4f}; por tipo_norm {dict(por_tipo)}; por alcance {dict(por_alc)}")
    p("")
    p("-- Primeros prompts completos (sin clave) --")
    for f in llamadas[:n_prompts]:
        s, u = construir_prompts(f["it"], candidatos_de(f["it"], idx), idx)
        p(f"### CUI {f['it']['cui']} (orden {f['it']['orden']}, {f['it']['tipo_norm']}, {f['it']['alcance']})")
        p("[system]")
        p(s)
        p("[user]")
        p(u)
        p("")
    return "\n".join(out)


# ---------------------------------------------------------------- lotes para agentes (sin API)

INSTR_LOTE = (
    "INSTRUCCIONES DEL LOTE. Eres un modelo generativo: lee cada ficha y responde con tu propio juicio de lectura. "
    "PROHIBIDO escribir o ejecutar codigo, scripts, comandos, busquedas o herramientas para resolver las fichas "
    "(ni regex, ni grep, ni python). Solo puedes usar la herramienta de escritura de archivos para guardar tu respuesta.\n"
    "Aplica a CADA ficha las reglas siguientes y devuelve UNA linea JSON por ficha (formato JSON Lines), con la clave "
    '"cui" al inicio, en el archivo indicado. Una linea por ficha, sin comentarios ni markdown.\n\n'
)


def exportar_lote(cola, idx, ruta, items):
    """Escribe un archivo de entrada con las fichas `items` (solo las que tienen candidatos)."""
    partes = [INSTR_LOTE, "REGLAS (iguales para todas las fichas)\n" + SYSTEM_BASE.replace("Responde SOLO con un objeto JSON, sin texto adicional, con las claves:",
              'Cada linea de salida es un objeto JSON con "cui" (cadena, la de la ficha) y ademas estas claves:'), ""]
    n = 0
    for it in items:
        cands = candidatos_de(it, idx)
        if not cands:
            continue
        system, user = construir_prompts(it, cands, idx)
        adenda = system[len(SYSTEM_BASE):].strip()
        partes.append(f"===== FICHA cui={it['cui']} =====")
        if adenda:
            partes.append("Nota de tipo: " + adenda)
        partes.append(user.replace("\n\nDevuelve el JSON.", ""))
        partes.append("")
        n += 1
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n".join(partes))
    return n


def importar_lote(cola, idx, ruta_salida, ruta_destino, modelo):
    """Valida las lineas del agente con el mismo validador. Escribe en ruta_destino (jsonl). Devuelve resumen."""
    global MODELO
    MODELO = modelo
    por_cui = {str(it["cui"]): it for it in cola}
    vistos, ok, malos = set(), 0, []
    with open(ruta_salida, encoding="utf-8") as f, open(ruta_destino, "w", encoding="utf-8") as g:
        for num, linea in enumerate(f, 1):
            if not linea.strip():
                continue
            o = parsear_json(linea)
            cui = str(o.get("cui")) if o else None
            if cui not in por_cui or cui in vistos:
                malos.append((num, "cui desconocido o repetido"))
                continue
            vistos.add(cui)
            it = por_cui[cui]
            cands = candidatos_de(it, idx)
            val = validar_respuesta(it["texto"], [w["c"]["codigo"] for w in cands], linea)
            res = armar_resultado(it, cands, it["conjunto"], val, None, False, True, idx)
            g.write(json.dumps(res, ensure_ascii=False) + "\n")
            ok += 1
    return {"leidas_ok": ok, "lineas_malas": malos, "cui_vistos": vistos}


def comparar_resultados(ruta_a, ruta_b):
    """Compara mencionados por CUI entre dos jsonl. Devuelve texto."""
    a = {str(r["cui"]): r for r in leer_jsonl(ruta_a)}
    b = {str(r["cui"]): r for r in leer_jsonl(ruta_b)}
    comunes = sorted(set(a) & set(b))
    igual = tp = fp = fn = 0
    difer = []
    for c in comunes:
        sa, sb = set(a[c]["mencionados"]), set(b[c]["mencionados"])
        tp += len(sa & sb)
        fp += len(sb - sa)
        fn += len(sa - sb)
        if sa == sb:
            igual += 1
        else:
            difer.append((c, sorted(sa), sorted(sb), b[c]["cita_invalida"], b[c]["descartado"]))
    out = [f"fichas comparadas: {len(comunes)}; conjunto de CCPP identico: {igual}",
           f"CCPP en ambos: {tp}; solo en el nuevo: {fp}; solo en la referencia: {fn}",
           f"descartadas por validador (nuevo): {sum(1 for c in comunes if b[c]['descartado'])}"]
    for c, sa, sb, ci, de in difer:
        out.append(f"  {c}: ref={sa} nuevo={sb} cita_invalida={ci} descartado={de}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="no llama a la API; imprime resumen")
    ap.add_argument("--env", help="archivo .env con DEEPSEEK_KEY (solo fase 2)")
    ap.add_argument("--tope", type=float, default=TOPE_DEFAULT, help="tope de gasto USD (duro)")
    ap.add_argument("--proveedor", choices=sorted(PROVEEDORES), default="deepseek")
    ap.add_argument("--limite", type=int, default=None, help="procesar como maximo N CUI pendientes")
    ap.add_argument("--lote", type=int, default=40, help="CUI por tanda; dentro de la tanda se agrupa por tipo y distrito")
    ap.add_argument("--exportar-lote", metavar="ARCHIVO", help="escribe un archivo de entrada para un agente")
    ap.add_argument("--n", type=int, default=25, help="fichas por lote")
    ap.add_argument("--muestra", choices=["procesados", "pendientes"], default="pendientes")
    ap.add_argument("--salto", type=int, default=0, help="pendientes: omitir las primeras N; procesados: desplazamiento")
    ap.add_argument("--importar-lote", metavar="ARCHIVO", help="valida la salida jsonl de un agente")
    ap.add_argument("--destino", help="jsonl donde se escribe lo importado (por defecto junto al archivo)")
    ap.add_argument("--modelo-lote", default="agy-gemini-3.8-flash")
    ap.add_argument("--comparar", action="store_true", help="con --importar-lote: compara con resultados.jsonl")
    args = ap.parse_args(argv)

    datos = cargar_datos()
    idx = Indice(datos["padron"], datos["admin"])
    cola, excluidos, resumen = construir_cola(datos["universo"], idx)
    if args.exportar_lote or args.importar_lote:
        ruta_res = os.path.join(SALIDA, "resultados.jsonl")
        if args.exportar_lote:
            hechos = {str(r["cui"]): r for r in leer_jsonl(ruta_res)}
            if args.muestra == "pendientes":
                base = [it for it in cola if str(it["cui"]) not in hechos and candidatos_de(it, idx)]
                items = base[args.salto:args.salto + args.n]
            else:  # procesados con llamada real, repartidos de forma uniforme y determinista
                base = [it for it in cola if str(it["cui"]) in hechos and hechos[str(it["cui"])].get("llamada_api")]
                paso = max(1, len(base) // args.n)
                items = base[args.salto::paso][:args.n]
            n = exportar_lote(cola, idx, args.exportar_lote, items)
            print(f"lote escrito: {n} fichas -> {args.exportar_lote}")
        else:
            destino = args.destino or args.importar_lote + ".validado.jsonl"
            r = importar_lote(cola, idx, args.importar_lote, destino, args.modelo_lote)
            print(f"lineas ok: {r['leidas_ok']}; malas: {r['lineas_malas']}")
            if args.comparar:
                print(comparar_resultados(ruta_res, destino))
        return 0
    escribir_csvs(cola, excluidos, SALIDA)
    if args.dry_run:
        print(dry_run(cola, excluidos, resumen, idx))
        return 0
    if not args.env:
        raise ErrorConfig("Falta --env (o use --dry-run). La fase 2 no se ejecuta en esta fase.")
    cfg = configurar_proveedor(args.proveedor)
    cliente = ClienteDeepSeek(leer_clave(args.env, cfg["clave"]), url=cfg["url"])
    estado = ejecutar(cola, idx, cliente, args.tope, limite=args.limite, lote=args.lote)
    print(f"estado: {estado}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ErrorConfig as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        sys.exit(2)
