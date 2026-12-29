"""Subsistema de vinculación CUI-CCPP (Oleada 3)."""
from .normalizar import (
    CONTEXTO_ADMIN,
    detectar_tipo,
    norm,
    norm_name_variants,
    normalizar_inversion,
)
from .reglas import (
    candidatos,
    cargar_seleccion_json,
    hibrido,
    limpiar_fuente_datos,
    preseleccionar,
    registrar_fuente_datos,
    registrar_padron_ubigeo,
    reglas,
    reglas_estrictas,
    similitud_en_texto,
)
from .tipos import Candidato, Propuesta, Resultado, Veredicto

__all__ = [
    # Tipos de contrato
    "Candidato",
    "Resultado",
    "Propuesta",
    "Veredicto",
    # Funciones de contrato de Pista A
    "candidatos",
    "reglas_estrictas",
    # Funciones de normalización
    "norm",
    "norm_name_variants",
    "detectar_tipo",
    "normalizar_inversion",
    "CONTEXTO_ADMIN",
    # Motor de reglas y utilidades
    "reglas",
    "preseleccionar",
    "similitud_en_texto",
    "hibrido",
    "cargar_seleccion_json",
    "registrar_fuente_datos",
    "registrar_padron_ubigeo",
    "limpiar_fuente_datos",
]
