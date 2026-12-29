"""Motor de reglas para vinculación CUI-CCPP y gestión de candidatos.

Productiviza las reglas del piloto (piloto/reglas.py y piloto2/03_reglas.py).
"""
from __future__ import annotations

import difflib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from .normalizar import CONTEXTO_ADMIN, norm, norm_name_variants, normalizar_inversion
from .tipos import Candidato, Resultado

# Almacén en memoria para fuentes de datos (para tests y ejecución autónoma)
_DATA_SOURCE: Dict[str, Dict[str, Any]] = {}
_PADRON_UBIGEO: Dict[str, List[Candidato]] = {}


def _spans(tn: str, v: str) -> List[Tuple[int, int]]:
    """Encuentra spans donde 'v' aparece como palabra completa en 'tn'."""
    pattern = r"(?<![A-Z0-9])" + re.escape(v) + r"(?![A-Z0-9])"
    return [(m.start(), m.end()) for m in re.finditer(pattern, tn)]


def _extraer_cand_info(c: Any) -> Tuple[str, str, str, Optional[int]]:
    """Extrae (codigo, nombre, ubigeo, poblacion) de un candidato."""
    if isinstance(c, Candidato):
        return c.codigo, c.nombre, c.ubigeo, c.poblacion
    if isinstance(c, dict):
        cod = str(c.get("codigo") or c.get("codigo_inei") or "")
        nom = str(c.get("nombre") or "")
        ubi = str(c.get("ubigeo") or "")
        pob = c.get("poblacion")
        return cod, nom, ubi, int(pob) if pob is not None else None
    cod = str(getattr(c, "codigo", getattr(c, "codigo_inei", "")))
    nom = str(getattr(c, "nombre", ""))
    ubi = str(getattr(c, "ubigeo", ""))
    pob = getattr(c, "poblacion", None)
    return cod, nom, ubi, int(pob) if pob is not None else None


def reglas(
    texto: str,
    candidatos: Union[List[Candidato], List[Dict[str, Any]]],
    estricto: bool = True,
) -> List[str]:
    """Devuelve lista de códigos de CCPP cuyo nombre (>=4 letras) aparece como palabra completa en el texto.

    estricto=True:
    - descarta coincidencias precedidas inmediatamente por contexto administrativo (DISTRITO DE, PROVINCIA DE, etc.)
    - descarta subcadenas contenidas en coincidencias más largas (ej. SAN JUAN dentro de SAN JUAN BAUTISTA).
    """
    tn = norm(texto)
    hits: Dict[str, List[Tuple[int, int]]] = {}
    for c in candidatos:
        cod, nom, _, _ = _extraer_cand_info(c)
        sp: List[Tuple[int, int]] = []
        for v in norm_name_variants(nom):
            if len(v) < 4:
                continue
            sp.extend(_spans(tn, v))
        if sp:
            hits[cod] = sp

    if not estricto:
        return sorted(hits.keys())

    todos = [s for sp in hits.values() for s in sp]
    out: List[str] = []
    for cod, sp in hits.items():
        validos = []
        for a, b in sp:
            if CONTEXTO_ADMIN.search(tn[:a].rstrip()):
                continue
            if any((a2 <= a and b <= b2 and (b2 - a2) > (b - a)) for (a2, b2) in todos):
                continue
            validos.append((a, b))
        if validos:
            out.append(cod)

    return sorted(out)


def preseleccionar(
    texto: str,
    candidatos: Union[List[Candidato], List[Dict[str, Any]]],
    k: int = 60,
) -> Tuple[List[Any], bool]:
    """Si hay >150 candidatos, preselecciona top k por coincidencias de reglas y similitud difflib."""
    if len(candidatos) <= 150:
        return candidatos, False

    tn = norm(texto)
    w = tn.split()
    exactos = set(reglas(texto, candidatos, estricto=False))
    ng: Dict[int, List[str]] = {}
    for n in range(1, 5):
        ng[n] = [" ".join(w[i : i + n]) for i in range(len(w) - n + 1)]

    def score(c: Any) -> float:
        cod, nom, _, _ = _extraer_cand_info(c)
        if cod in exactos:
            return 2.0
        best = 0.0
        for v in norm_name_variants(nom):
            if len(v) < 4:
                continue
            n_words = min(4, len(v.split()))
            for g in ng.get(n_words, []):
                if abs(len(g) - len(v)) > 3:
                    continue
                r = difflib.SequenceMatcher(None, g, v).ratio()
                if r > best:
                    best = r
        return best

    def pob_val(c: Any) -> int:
        _, _, _, pob = _extraer_cand_info(c)
        return pob or 0

    sc = sorted(candidatos, key=lambda c: (-score(c), -pob_val(c)))
    return sc[:k], True


def similitud_en_texto(texto: str, nombre: str) -> float:
    """Mejor razón difflib entre el nombre del CCPP y cualquier n-grama del texto."""
    w = norm(texto).split()
    best = 0.0
    for v in norm_name_variants(nombre):
        n = len(v.split())
        for i in range(len(w) - n + 1):
            g = " ".join(w[i : i + n])
            if abs(len(g) - len(v)) > 4:
                continue
            best = max(best, difflib.SequenceMatcher(None, g, v).ratio())
    return best


def hibrido(
    texto: str,
    candidatos: Union[List[Candidato], List[Dict[str, Any]]],
    mencionados_llm: List[str],
    estricto_codes: List[str],
    umbral: float = 0.80,
) -> List[str]:
    """Acepta lo propuesto por el LLM si las reglas lo confirman o similitud en texto >= umbral."""
    nm = {}
    for c in candidatos:
        cod, nom, _, _ = _extraer_cand_info(c)
        nm[cod] = nom
    return sorted(
        c
        for c in mencionados_llm
        if c in estricto_codes or similitud_en_texto(texto, nm.get(c, "")) >= umbral
    )


# --- Gestión de fuentes de datos y contrato de Pista A ---


def registrar_fuente_datos(cui: str, datos: Dict[str, Any]) -> None:
    """Registra datos de un CUI en memoria."""
    _DATA_SOURCE[cui] = datos


def registrar_padron_ubigeo(ubigeo: str, lista_candidatos: List[Candidato]) -> None:
    """Registra lista de candidatos para un UBIGEO en memoria."""
    _PADRON_UBIGEO[ubigeo] = lista_candidatos


def limpiar_fuente_datos() -> None:
    """Limpia las fuentes de datos en memoria."""
    _DATA_SOURCE.clear()
    _PADRON_UBIGEO.clear()


def cargar_seleccion_json(ruta: Optional[str] = None) -> int:
    """Carga explícitamente CUI y candidatos desde un archivo JSON (tests o evaluación offline)."""
    if not ruta or not os.path.isfile(ruta):
        return 0

    with open(ruta, encoding="utf-8") as f:
        data = json.load(f)

    for item in data:
        cui = item["cui"]
        _DATA_SOURCE[cui] = item
        ubi = item.get("ubigeo") or ""
        if ubi and ubi not in _PADRON_UBIGEO:
            cands = []
            for c in item.get("candidatos", []):
                cod, nom, _, pob = _extraer_cand_info(c)
                cands.append(Candidato(codigo=cod, nombre=nom, ubigeo=ubi, poblacion=pob))
            _PADRON_UBIGEO[ubi] = cands

    return len(data)


def _obtener_candidatos_django(ubigeo: str) -> Optional[List[Candidato]]:
    """Intenta consultar CentroPoblado desde Django si está configurado."""
    try:
        from django.apps import apps

        if not apps.ready:
            return None
        CentroPoblado = apps.get_model("core", "CentroPoblado")
        qs = CentroPoblado.objects.filter(ubigeo=ubigeo).order_by("-poblacion", "codigo_inei")
        return [
            Candidato(
                codigo=cp.codigo_inei,
                nombre=cp.nombre,
                ubigeo=cp.ubigeo,
                poblacion=cp.poblacion,
            )
            for cp in qs
        ]
    except Exception:
        return None


def _obtener_proyecto_django(cui: str) -> Optional[Dict[str, Any]]:
    """Intenta consultar InvestmentProject desde Django si está configurado."""
    try:
        from django.apps import apps

        if not apps.ready:
            return None
        InvestmentProject = apps.get_model("core", "InvestmentProject")
        proj = InvestmentProject.objects.filter(codigo_inversion=cui).first()
        if proj:
            return normalizar_inversion(proj)
    except Exception:
        return None
    return None


def candidatos(cui: str) -> List[Candidato]:
    """Devuelve lista de Candidato para el CUI dado desde fuente precargada o PostGIS."""
    if cui in _DATA_SOURCE:
        item = _DATA_SOURCE[cui]
        ubi = item.get("ubigeo") or ""
        cands_raw = item.get("candidatos", [])
        return [
            Candidato(
                codigo=c["codigo"],
                nombre=c["nombre"],
                ubigeo=ubi,
                poblacion=c.get("poblacion"),
            )
            for c in cands_raw
        ]

    proj = _obtener_proyecto_django(cui)
    if proj and proj.get("ubigeo"):
        ubi = proj["ubigeo"]
        cands_dj = _obtener_candidatos_django(ubi)
        if cands_dj is not None:
            return cands_dj

    return []


def reglas_estrictas(
    cui: str,
    texto: Optional[str] = None,
    candidatos_lista: Optional[Union[List[Candidato], List[Dict[str, Any]]]] = None,
) -> Resultado:
    """Contrato Pista A: Evalúa reglas estrictas sobre el CUI.

    Si dan exactamente 1 CCPP, se asigna nivel='A' con evidencia de coincidencia única.
    Si dan 0 o >= 2, nivel='' o 'B' (no aceptado directamente en paso 1 de la cascada).
    """
    if texto is None or candidatos_lista is None:
        if cui not in _DATA_SOURCE and not _DATA_SOURCE:
            cargar_seleccion_json()

        if cui in _DATA_SOURCE:
            item = _DATA_SOURCE[cui]
            if texto is None:
                texto = item.get("texto", "")
            if candidatos_lista is None:
                candidatos_lista = candidatos(cui)
        else:
            proj = _obtener_proyecto_django(cui)
            if proj:
                if texto is None:
                    texto = proj.get("texto", "")
                if candidatos_lista is None:
                    candidatos_lista = candidatos(cui)
            else:
                texto = texto or ""
                candidatos_lista = candidatos_lista or []

    codigos = reglas(texto, candidatos_lista, estricto=True)

    if len(codigos) == 1:
        return Resultado(
            codigos=codigos,
            nivel="A",
            evidencia=f"Regla estricta: coincidencia única ({codigos[0]})",
        )
    elif len(codigos) > 1:
        return Resultado(
            codigos=codigos,
            nivel="B",
            evidencia=f"Regla estricta: múltiples coincidencias ({len(codigos)})",
        )
    else:
        return Resultado(
            codigos=[],
            nivel="",
            evidencia="Regla estricta: sin coincidencias",
        )
