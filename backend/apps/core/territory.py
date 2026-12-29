"""Fuente única de constantes y normalización territorial del Perú (T2, macros, Lima/Callao)."""

from __future__ import annotations

import unicodedata
from typing import Any

LIMA_METROPOLITANA_CALLAO = "LIMA METROPOLITANA - CALLAO"
LIMA_REGION_NORTE = "LIMA REGION NORTE"
LIMA_REGION_SUR = "LIMA REGION SUR"

MACRO_BY_DEPARTMENT: dict[str, str] = {
    "ANCASH": "NORTE",
    "CAJAMARCA": "NORTE",
    "LA LIBERTAD": "NORTE",
    "LAMBAYEQUE": "NORTE",
    "PIURA": "NORTE",
    "TUMBES": "NORTE",
    "APURIMAC": "CENTRO",
    "AYACUCHO": "CENTRO",
    "HUANCAVELICA": "CENTRO",
    "HUANUCO": "CENTRO",
    "JUNIN": "CENTRO",
    "PASCO": "CENTRO",
    "AREQUIPA": "SUR",
    "CUSCO": "SUR",
    "ICA": "SUR",
    "MOQUEGUA": "SUR",
    "PUNO": "SUR",
    "TACNA": "SUR",
    "AMAZONAS": "ORIENTE",
    "LORETO": "ORIENTE",
    "MADRE DE DIOS": "ORIENTE",
    "SAN MARTIN": "ORIENTE",
    "UCAYALI": "ORIENTE",
    "LIMA METROPOLITANA - CALLAO": "LIMA",
    "LIMA REGION NORTE": "NORTE",
    "LIMA REGION SUR": "SUR",
}

LIMA_NORTE_PROVINCIAS = {"BARRANCA", "CAJATAMBO", "CANTA", "HUARAL", "HUAURA", "OYON"}
LIMA_SUR_PROVINCIAS = {"CAÑETE", "HUAROCHIRI", "YAUYOS"}
VALID_MACROS = {"NORTE", "CENTRO", "SUR", "ORIENTE", "LIMA"}

T2_UNIT_PREFIXES: dict[str, str] = {
    department.replace(" ", "_").replace("-", "_"): department
    for department in MACRO_BY_DEPARTMENT
}
T2_UNIT_PREFIXES.update(
    {
        "LIMA_METROPOLITANA": LIMA_METROPOLITANA_CALLAO,
        "LIMA_REGION_NORTE": LIMA_REGION_NORTE,
        "LIMA_REGION_SUR": LIMA_REGION_SUR,
    }
)

REGION_UNIT_ALIASES: dict[str, tuple[str, ...]] = {
    "CALLAO": ("LIMA_METROPOLITANA_CALLAO", "LIMA_METROPOLITANA"),
    "LIMA_PROVINCIAS": ("LIMA_REGION_NORTE", "LIMA_REGION_SUR"),
}


def normalize_text(value: Any) -> str:
    """Normaliza texto eliminando diacríticos, en mayúsculas y sin espacios extremos."""
    folded = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in folded if not unicodedata.combining(ch)).upper().strip()


def normalize_unit_name(value: Any) -> str:
    """Normaliza nombres de unidades territoriales colapsando guiones bajos y espacios."""
    return " ".join(normalize_text(value).replace("_", " ").split())


_LIMA_NORTE_NORM = {normalize_text(prov) for prov in LIMA_NORTE_PROVINCIAS}
_LIMA_SUR_NORM = {normalize_text(prov) for prov in LIMA_SUR_PROVINCIAS} | {"IMPERIAL"}


def canonical_region(dept_raw: str | None, provincia_raw: str | None = None) -> str:
    """Resuelve departamento/provincia crudos al nombre canónico de región T2."""
    dept = normalize_text(dept_raw)
    if not dept:
        return ""
    if dept in {"CALLAO", "LIMA METROPOLITANA", LIMA_METROPOLITANA_CALLAO}:
        return LIMA_METROPOLITANA_CALLAO
    if dept == "LIMA":
        prov = normalize_text(provincia_raw)
        if prov in _LIMA_NORTE_NORM:
            return LIMA_REGION_NORTE
        if prov in _LIMA_SUR_NORM:
            return LIMA_REGION_SUR
        return LIMA_METROPOLITANA_CALLAO
    return dept


def departments_for_region(region: str) -> set[str]:
    """Departamentos declarados compatibles con una región T2."""
    r = normalize_unit_name(region)
    if r.startswith("LIMA METROPOLITANA"):
        return {"LIMA", "CALLAO"}
    if r.startswith("LIMA"):
        return {"LIMA"}
    return {r}
