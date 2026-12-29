"""Tipos de datos del subsistema de vinculación CUI-CCPP (Oleada 3)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Candidato:
    codigo: str
    nombre: str
    ubigeo: str
    poblacion: Optional[int] = None


@dataclass
class Resultado:
    codigos: List[str]
    nivel: str
    evidencia: str = ""


@dataclass
class Propuesta:
    codigos: List[str]
    citas: List[str] = field(default_factory=list)
    modelo: str = ""
    prompt_version: str = ""
    # Contexto que el verificador necesita para formular las preguntas
    cui: str = ""
    texto: str = ""
    candidatos: List["Candidato"] = field(default_factory=list)


@dataclass
class Veredicto:
    codigo: str
    prob: float
    aceptado: bool
    revisar: bool = False
