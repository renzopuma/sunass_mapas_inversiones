"""Cliente verificador JEV (OpenRouter / TypeSafe) para validación de vínculos CUI-CCPP.

Utiliza la API de decisiones de OpenRouter (System One / JEV):
- Endpoint: POST https://openrouter.ai/api/alpha/decisions
- Modelo: ~typesafe/jev-latest
- Preguntas: un Noul por candidato ("el texto nombra explícitamente X como localidad de la obra")
- Evaluación: dos órdenes barajados distintos (run 1 y run 2)
- Decisión: umbral 0.5; si las decisiones discrepan entre órdenes -> revisar=True
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from apps.core.linking.tipos import Candidato, Propuesta, Resultado, Veredicto
except ImportError:
    @dataclass
    class Candidato:
        codigo: str
        nombre: str
        ubigeo: str

    @dataclass
    class Resultado:
        codigos: List[str]
        nivel: str
        evidencia: str

    @dataclass
    class Propuesta:
        codigos: List[str]
        citas: List[str]
        modelo: str
        prompt_version: str
        cui: Optional[str] = None
        texto: Optional[str] = None
        candidatos: Optional[List[Candidato]] = None

    @dataclass
    class Veredicto:
        codigo: str
        prob: float
        aceptado: bool
        revisar: bool


MODELO_JEV = "~typesafe/jev-latest"
URL_DECISIONS = "https://openrouter.ai/api/alpha/decisions"
UMBRAL_DEFAULT = 0.5
MAX_PREGUNTAS_POR_CHUNK = 120


def construir_preguntas_noul(candidatos: List[Candidato]) -> Tuple[Dict[str, Dict[str, str]], Dict[str, str]]:
    """Genera las preguntas Noul para una lista de candidatos.
    
    Retorna:
        - diccionario con las preguntas para la API de decisiones
        - mapeo de id de pregunta a código de centro poblado
    """
    conteo_nombres: Dict[str, int] = {}
    for c in candidatos:
        conteo_nombres[c.nombre] = conteo_nombres.get(c.nombre, 0) + 1

    preguntas: Dict[str, Dict[str, str]] = {}
    clave_codigo: Dict[str, str] = {}

    for c in candidatos:
        nombre_display = (
            c.nombre
            if conteo_nombres[c.nombre] == 1
            else f"{c.nombre} [{c.codigo[-4:] if len(c.codigo) >= 4 else c.codigo}]"
        )
        q_id = f"n_{c.codigo}"
        clave_codigo[q_id] = c.codigo
        preguntas[q_id] = {
            "type": "noul",
            "instructions": (
                f'Segun el texto, el centro poblado "{nombre_display}" es nombrado '
                f'explicitamente como localidad de la obra (no solo como distrito, '
                f'provincia, calle o referencia lejana)?'
            ),
        }

    return preguntas, clave_codigo


def llamar_api_decisions(
    texto: str,
    preguntas: Dict[str, Any],
    modelo: str = MODELO_JEV,
    api_key: Optional[str] = None,
    cliente_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    timeout: int = 60,
    max_retries: int = 3,
) -> Dict[str, Any]:
    """Ejecuta la llamada a la API de decisiones de OpenRouter.
    
    Si se proporciona cliente_fn (para tests o mocks), se invoca directamente sin red.
    """
    if cliente_fn is not None:
        return cliente_fn(texto=texto, preguntas=preguntas, modelo=modelo)

    key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY no encontrada en el entorno ni en argumentos")

    body = {
        "model": modelo,
        "state": texto,
        "questions": preguntas,
    }
    payload = json.dumps(body).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    ultimo_error = None
    for intento in range(max_retries):
        try:
            req = urllib.request.Request(URL_DECISIONS, data=payload, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data
        except urllib.error.HTTPError as ex:
            ultimo_error = ex
            if ex.code in (429, 500, 502, 503, 504) and intento < max_retries - 1:
                time.sleep(2 ** intento)
                continue
            raise RuntimeError(f"Error HTTP {ex.code} al llamar a decisions JEV") from ex
        except Exception as ex:
            ultimo_error = ex
            if intento < max_retries - 1:
                time.sleep(2 ** intento)
                continue
            raise RuntimeError(f"Fallo en llamada a decisions JEV: {ex}") from ex

    raise RuntimeError(f"Agotados reintentos para decisions JEV: {ultimo_error}")


def consultar_orden_jev(
    candidatos_ordenados: List[Candidato],
    texto: str,
    modelo: str = MODELO_JEV,
    api_key: Optional[str] = None,
    cliente_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Tuple[Dict[str, float], float]:
    """Consulta JEV para una lista de candidatos en un orden específico.
    
    Retorna un diccionario {ccpp_codigo: probabilidad_noul} y el costo en USD.
    """
    if not candidatos_ordenados:
        return {}, 0.0

    preguntas, _ = construir_preguntas_noul(candidatos_ordenados)
    items = list(preguntas.items())
    
    # Dividir en chunks si supera el máximo por solicitud
    chunks = [
        dict(items[i : i + MAX_PREGUNTAS_POR_CHUNK])
        for i in range(0, len(items), MAX_PREGUNTAS_POR_CHUNK)
    ]

    probabilidades: Dict[str, float] = {}
    costo_total = 0.0

    for ch in chunks:
        resp = llamar_api_decisions(
            texto=texto,
            preguntas=ch,
            modelo=modelo,
            api_key=api_key,
            cliente_fn=cliente_fn,
        )
        answers = resp.get("answers") or {}
        usage = resp.get("usage") or {}
        costo_total += float(usage.get("cost") or 0.0)

        for q_id in ch:
            ans = answers.get(q_id) or {}
            # El campo puede venir como 'noul' (número) o float directo
            p = ans.get("noul") if isinstance(ans, dict) else None
            cod = q_id[2:] if q_id.startswith("n_") else q_id
            if p is not None:
                probabilidades[cod] = float(p)
            else:
                probabilidades[cod] = 0.0

    return probabilidades, costo_total


def verificar_candidatos_dos_ordenes(
    cui: str,
    texto: str,
    candidatos: List[Candidato],
    codigos_a_verificar: List[str],
    umbral: float = UMBRAL_DEFAULT,
    modelo: str = MODELO_JEV,
    api_key: Optional[str] = None,
    cliente_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    seed1: Optional[str] = None,
    seed2: Optional[str] = None,
) -> Tuple[Dict[str, Veredicto], float]:
    """Evalúa candidatos con JEV barajando dos órdenes distintos.
    
    Regla:
    - Se evalúan las preguntas Noul en dos permutaciones aleatorias.
    - Se determina decisión en orden 1 (p1 >= umbral) y en orden 2 (p2 >= umbral).
    - Si las decisiones discrepan: revisar=True, aceptado=False.
    - Si ambas aceptan: revisar=False, aceptado=True.
    - Si ambas rechazan: revisar=False, aceptado=False.
    - Probabilidad final = promedio entre p1 y p2.
    """
    if not candidatos:
        # Si no hay lista de candidatos completa, generar con los códigos a verificar
        candidatos = [
            Candidato(codigo=cod, nombre=cod, ubigeo="") for cod in codigos_a_verificar
        ]

    # Orden 1
    s1 = seed1 if seed1 is not None else f"{cui}-run1"
    cand_orden1 = list(candidatos)
    random.Random(s1).shuffle(cand_orden1)
    probs_1, costo1 = consultar_orden_jev(
        candidatos_ordenados=cand_orden1,
        texto=texto,
        modelo=modelo,
        api_key=api_key,
        cliente_fn=cliente_fn,
    )

    # Orden 2
    s2 = seed2 if seed2 is not None else f"{cui}-run2"
    cand_orden2 = list(candidatos)
    random.Random(s2).shuffle(cand_orden2)
    probs_2, costo2 = consultar_orden_jev(
        candidatos_ordenados=cand_orden2,
        texto=texto,
        modelo=modelo,
        api_key=api_key,
        cliente_fn=cliente_fn,
    )

    veredictos: Dict[str, Veredicto] = {}
    costo_total = costo1 + costo2

    for cod in codigos_a_verificar:
        p1 = probs_1.get(cod, 0.0)
        p2 = probs_2.get(cod, 0.0)

        dec1 = p1 >= umbral
        dec2 = p2 >= umbral
        prob_promedio = round((p1 + p2) / 2.0, 4)

        if dec1 != dec2:
            # Desacuerdo entre órdenes -> revisión humana
            veredictos[cod] = Veredicto(
                codigo=cod,
                prob=prob_promedio,
                aceptado=False,
                revisar=True,
            )
        else:
            veredictos[cod] = Veredicto(
                codigo=cod,
                prob=prob_promedio,
                aceptado=dec1,
                revisar=False,
            )

    return veredictos, costo_total


def verificar(
    propuesta: Propuesta,
    texto: Optional[str] = None,
    candidatos: Optional[List[Candidato]] = None,
    umbral: float = UMBRAL_DEFAULT,
    cliente_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    api_key: Optional[str] = None,
    seed1: Optional[str] = None,
    seed2: Optional[str] = None,
) -> Veredicto:
    """Función de verificación según contrato Pista C:
    
    C verificar(propuesta) -> Veredicto
    """
    if not propuesta.codigos:
        return Veredicto(codigo="", prob=0.0, aceptado=False, revisar=False)

    txt = texto or getattr(propuesta, "texto", None) or ""
    cands = candidatos or getattr(propuesta, "candidatos", None) or []
    cui = getattr(propuesta, "cui", None) or "000000"

    veredictos, _ = verificar_candidatos_dos_ordenes(
        cui=cui,
        texto=txt,
        candidatos=cands,
        codigos_a_verificar=propuesta.codigos,
        umbral=umbral,
        modelo=MODELO_JEV,
        api_key=api_key,
        cliente_fn=cliente_fn,
        seed1=seed1,
        seed2=seed2,
    )

    # Retorna el veredicto del primer código propuesto
    primer_codigo = propuesta.codigos[0]
    return veredictos.get(
        primer_codigo,
        Veredicto(codigo=primer_codigo, prob=0.0, aceptado=False, revisar=False),
    )


def verificar_todos(
    propuesta: Propuesta,
    texto: Optional[str] = None,
    candidatos: Optional[List[Candidato]] = None,
    umbral: float = UMBRAL_DEFAULT,
    cliente_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    api_key: Optional[str] = None,
    seed1: Optional[str] = None,
    seed2: Optional[str] = None,
) -> Tuple[List[Veredicto], float]:
    """Verifica todos los códigos de la propuesta y retorna la lista de veredictos y costo."""
    if not propuesta.codigos:
        return [], 0.0

    txt = texto or getattr(propuesta, "texto", None) or ""
    cands = candidatos or getattr(propuesta, "candidatos", None) or []
    cui = getattr(propuesta, "cui", None) or "000000"

    veredictos_dict, costo = verificar_candidatos_dos_ordenes(
        cui=cui,
        texto=txt,
        candidatos=cands,
        codigos_a_verificar=propuesta.codigos,
        umbral=umbral,
        modelo=MODELO_JEV,
        api_key=api_key,
        cliente_fn=cliente_fn,
        seed1=seed1,
        seed2=seed2,
    )

    lista = [
        veredictos_dict.get(
            cod,
            Veredicto(codigo=cod, prob=0.0, aceptado=False, revisar=False),
        )
        for cod in propuesta.codigos
    ]
    return lista, costo
