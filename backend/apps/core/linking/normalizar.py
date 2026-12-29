"""Normalización de inversiones y textos para vinculación territorial CUI-CCPP."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Optional, Set

# Patrón para identificar menciones administrativas previas a un topónimo
CONTEXTO_ADMIN = re.compile(
    r"(DISTRITO|PROVINCIA|DEPARTAMENTO|REGION|DPTO|PROV|DIST)( DE| DEL)?$"
)

# Mapeo de tipos según valor en raw_payload["TIPO_INVERSION"]
TIPO_INVERSION_MAP = {
    "PROYECTO DE INVERSION": "PI",
    "PIP MAYOR (SNIP)": "PIP",
    "PIP MENOR (SNIP)": "PIP",
    "INVERSIONES IOARR": "IOARR",
    "INTERVENCIONES IRI": "IRI",
}


def norm(s: Optional[str]) -> str:
    """Normaliza texto: quita diacríticos, convierte a mayúsculas y reduce espacios no alfanuméricos."""
    s_norm = unicodedata.normalize("NFKD", s or "")
    s_norm = "".join(c for c in s_norm if not unicodedata.combining(c))
    s_norm = s_norm.upper()
    s_norm = re.sub(r"[^A-Z0-9]+", " ", s_norm)
    return re.sub(r"\s+", " ", s_norm).strip()


def norm_name_variants(nombre: Optional[str]) -> Set[str]:
    """Genera variantes normalizadas de un nombre de CCPP (completo, sin paréntesis y contenido)."""
    out = {norm(nombre)}
    m = re.match(r"^(.*?)\((.*?)\)(.*)$", nombre or "")
    if m:
        out.add(norm(m.group(1) + " " + m.group(3)))
        out.add(norm(m.group(2)))
    return {v for v in out if v}


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def detectar_tipo(raw_payload: Optional[Dict[str, Any]]) -> str:
    """Determina el tipo simplificado ('PI', 'PIP', 'IOARR', 'IRI', 'XY' u 'OTRO') a partir de raw_payload."""
    if not raw_payload or not isinstance(raw_payload, dict):
        return "XY"
    if "TIPO_INVERSION" not in raw_payload:
        return "XY"
    raw_tipo = str(raw_payload.get("TIPO_INVERSION") or "").strip()
    return TIPO_INVERSION_MAP.get(raw_tipo, "OTRO")


def normalizar_inversion(d: Any) -> Dict[str, Any]:
    """Normaliza un proyecto de inversión desde un dict o instancia de modelo.

    Devuelve dict con:
    - cui
    - tipo ('PI', 'PIP', 'IOARR', 'IRI', 'XY')
    - tipo_inv
    - ubigeo
    - texto
    - nombre_loc
    - id_ccpp
    - lat
    - lon
    - benef
    """
    if hasattr(d, "__dict__") and not isinstance(d, dict):
        raw_payload = getattr(d, "raw_payload", {}) or {}
        cui = str(getattr(d, "codigo_inversion", "") or getattr(d, "cui", ""))
        ubigeo = str(getattr(d, "ubigeo", "") or "")
        nombre = getattr(d, "nombre", "") or ""
        latitud = getattr(d, "latitud", None)
        longitud = getattr(d, "longitud", None)
        tipo_directo = getattr(d, "tipo", None)
        tipo_inv_directo = getattr(d, "tipo_inv", None)
        benef_directo = getattr(d, "benef", None)
        nl_directo = getattr(d, "nombre_loc", None)
        id_ccpp_directo = getattr(d, "id_ccpp", None)
    else:
        raw_payload = d.get("raw_payload") or {}
        cui = str(d.get("cui") or d.get("codigo_inversion") or "")
        ubigeo = str(d.get("ubigeo") or "")
        nombre = d.get("nombre") or ""
        latitud = d.get("latitud")
        longitud = d.get("longitud")
        tipo_directo = d.get("tipo")
        tipo_inv_directo = d.get("tipo_inv")
        benef_directo = d.get("benef")
        nl_directo = d.get("nombre_loc")
        id_ccpp_directo = d.get("id_ccpp")

    if tipo_directo:
        tipo = tipo_directo
    else:
        tipo = detectar_tipo(raw_payload)

    tipo_inv = tipo_inv_directo or raw_payload.get("TIPO_INVERSION") or ("XY" if tipo == "XY" else tipo)

    nl = None
    idc = None
    lat = _to_float(latitud)
    lon = _to_float(longitud)
    benef = benef_directo or raw_payload.get("NUM_HABITANTES_BENEF")

    if tipo in ("PI", "PIP"):
        alt = str(raw_payload.get("ALTERNATIVA") or (d.get("alternativa") if isinstance(d, dict) else "") or "").strip()
        nom = str(nombre or raw_payload.get("NOMBRE") or "").strip()
        texto = nom + (("\nALTERNATIVA: " + alt[:1800]) if alt else "")
    elif tipo in ("IOARR", "IRI"):
        nom_inv = raw_payload.get("NOMBRE_INVERSION") or (d.get("nombre_inversion") if isinstance(d, dict) else "") or nombre
        texto = str(nom_inv or "").strip()
    elif tipo == "XY":
        nom_pro = raw_payload.get("NOMBRE_PRO") or (d.get("nombre_pro") if isinstance(d, dict) else "") or nombre
        texto = str(nom_pro or "").strip()
        nl = nl_directo or raw_payload.get("NOMBRE_LOC")
        idc = id_ccpp_directo or raw_payload.get("ID_CCPP") or None
        xx = raw_payload.get("X") or (d.get("xx") if isinstance(d, dict) else None)
        yy = raw_payload.get("Y") or (d.get("yy") if isinstance(d, dict) else None)
        v_x = _to_float(xx) if xx is not None else None
        v_y = _to_float(yy) if yy is not None else None
        if v_x is not None and v_y is not None:
            if -85.0 <= v_x <= -65.0 and -22.0 <= v_y <= 2.0:
                lon = v_x
                lat = v_y
            elif -85.0 <= v_y <= -65.0 and -22.0 <= v_x <= 2.0:
                lat = v_x
                lon = v_y
            else:
                lon = v_x
                lat = v_y
        elif v_x is not None:
            if -85.0 <= v_x <= -65.0:
                lon = v_x
            else:
                lat = v_x
        elif v_y is not None:
            if -22.0 <= v_y <= 2.0:
                lat = v_y
            else:
                lon = v_y
    else:
        texto = str(nombre or "").strip()

    return {
        "cui": cui,
        "tipo": tipo,
        "tipo_inv": tipo_inv,
        "ubigeo": ubigeo,
        "texto": texto,
        "nombre_loc": nl,
        "id_ccpp": idc,
        "lat": lat,
        "lon": lon,
        "benef": benef,
    }
