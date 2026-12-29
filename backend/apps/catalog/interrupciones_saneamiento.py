"""Reglas puras de saneamiento del impacto (conexiones x duración) de interrupciones SUNASS.

Sin BD ni red (ver ``test_interrupciones_saneamiento.py`` y
``docs/qa/informe_saneamiento_impacto_interrupciones.md``).  No toca el dato crudo:
produce columnas *nuevas* (``InterrupcionImpactoSaneado``) a partir de las crudas.

Decisiones (cada umbral está medido en el informe):

* ``calidad_conexiones``: ``nula`` | ``atipica_alta`` | ``sin_referencia`` | ``ok``.
  Un valor es atípico si supera el **menor** de dos topes disponibles:
    - tope de referencia: ``tolerancia_referencia`` x viviendas INEI 2017 de los distritos que tocan
      los sectores de la EPS (``ref_eps``; opcional, es una cota superior generosa);
    - tope estadístico: ``umbral_atipico`` x P99 de conexiones de la EPS (solo con
      ``min_eventos_eps`` eventos no duplicados).
  Sin ninguno de los dos el valor se conserva y queda ``sin_referencia``.  Los atípicos no se borran:
  ``conexiones_saneadas`` es nulo y ``conexiones_acotadas`` = min(valor, tope) permite medir la variante
  "acotada" (sensibilidad).
* ``vigencia``: ``programado_futuro`` (inicio > ahora) | ``cerrado`` | ``activo_vigente`` | ``abierto_antiguo``.
  Un ``SERVICIO INTERRUMPIDO`` es vigente si su edad <= min(``vigencia_max_dias``,
  max(1, ceil(P95 de duración de cerrados del tipo y EPS / 24 h))); también si su fin estimado aún
  no venció y su edad <= ``vigencia_max_dias``.
* ``duracion_saneada_h``: cerrados = duración cruda (fin-inicio, o horas reportadas si la diferencia era
  negativa) salvo > ``duracion_max_h`` (nula, flag); activo_vigente = min(ahora, fin) - inicio;
  abierto_antiguo = min(ahora, fin) - inicio **solo si** es <= tope plausible (P99 de cerrados del tipo,
  máximo ``duracion_max_h``), si no nula; programado_futuro = nula.
* ``calidad_impacto`` (prioridad): duplicado > excluido_atipico > parcial_sin_conexiones >
  parcial_sin_duracion > excluido_geo_no_confiable > completo.
* Duplicados: misma (sector, EPS, inicio, fin); canónico = el que tiene conexiones (no nulas) y luego el menor
  ``objectid``.  Un mismo evento declarado (``codigo``) puede repetirse en varios sectores: se marca
  (``evento_clave``/``n_filas_evento``/``es_canonico_evento``) pero no se descarta, porque no se puede verificar si
  la cifra es el total del evento o la parte del sector.
* ``ahora`` es un parámetro (por defecto, la fecha de descarga de la carga) para que el resultado sea determinista.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Iterable, NamedTuple

VERSION_REGLAS = "saneamiento-v1"

CERRADO = "cerrado"
ACTIVO_VIGENTE = "activo_vigente"
ABIERTO_ANTIGUO = "abierto_antiguo"
PROGRAMADO_FUTURO = "programado_futuro"
VIGENCIAS = (CERRADO, ACTIVO_VIGENTE, ABIERTO_ANTIGUO, PROGRAMADO_FUTURO)

CALIDADES_CONEXIONES = ("ok", "atipica_alta", "nula", "sin_referencia")
CALIDADES_IMPACTO = (
    "completo",
    "parcial_sin_conexiones",
    "parcial_sin_duracion",
    "excluido_atipico",
    "excluido_geo_no_confiable",
    "duplicado",
)
SITUACION_ABIERTA = "SERVICIO INTERRUMPIDO"


@dataclass(frozen=True)
class Params:
    umbral_atipico: float = 3.0  # k x P99 de conexiones de la EPS
    vigencia_max_dias: float = 7.0
    duracion_max_h: float = 720.0  # 30 días (igual que ``duracion_extrema`` del importador)
    percentil_duracion: float = 0.99  # tope plausible de duración de abiertos antiguos
    percentil_vigencia: float = 0.95
    tolerancia_referencia: float = 1.10
    min_eventos_eps: int = 100
    min_cerrados_eps: int = 30
    factor_sector: float = 10.0  # solo flag informativo
    min_eventos_sector: int = 8
    piso_sector: int = 1000

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


PARAMS_SENSIBILIDAD = Params(umbral_atipico=5.0, vigencia_max_dias=14.0)


class EventoEntrada(NamedTuple):
    objectid: int
    sector_id: int | None
    eps: str | None
    tipo: str | None
    situacion: str
    conexiones: int | None
    inicio: datetime
    fin: datetime | None
    duracion_horas: float | None  # duración cruda del importador
    duracion_abierta: bool
    geo_no_confiable: bool
    codigo: str = ""


@dataclass
class Referencias:
    n_eventos_eps: dict[str | None, int] = field(default_factory=dict)
    p99_conexiones_eps: dict[str | None, int | None] = field(default_factory=dict)
    n_cerrados: dict[tuple, int] = field(default_factory=dict)
    p_vigencia_h: dict[tuple, float] = field(default_factory=dict)  # (tipo, eps) y (tipo, None)
    tope_duracion_abierto_h: dict[str | None, float] = field(default_factory=dict)
    mediana_sector: dict[int, float] = field(default_factory=dict)
    n_sector: dict[int, int] = field(default_factory=dict)
    ref_eps: dict[str, float] = field(default_factory=dict)


def percentil(valores: list[float], q: float):
    """Percentil por rango más cercano (``percentile_disc``): determinista y sin interpolar."""
    if not valores:
        return None
    ordenados = sorted(valores)
    return ordenados[max(0, math.ceil(q * len(ordenados)) - 1)]


def _mediana(valores: list[float]):
    ordenados = sorted(valores)
    n = len(ordenados)
    if not n:
        return None
    return ordenados[n // 2] if n % 2 else (ordenados[n // 2 - 1] + ordenados[n // 2]) / 2


# ---------------------------------------------------------------------------
# Duplicados y eventos repetidos
# ---------------------------------------------------------------------------
def marcar_duplicados(eventos: Iterable[EventoEntrada]) -> dict[int, tuple[bool, int | None]]:
    """objectid -> (es_duplicado, objectid_canónico).  Clave: (sector, EPS, inicio, fin)."""
    grupos: dict[tuple, list[EventoEntrada]] = defaultdict(list)
    out: dict[int, tuple[bool, int | None]] = {}
    for e in eventos:
        if e.sector_id is None:
            out[e.objectid] = (False, None)
        else:
            grupos[(e.sector_id, e.eps, e.inicio, e.fin)].append(e)
    for miembros in grupos.values():
        canonico = min(miembros, key=lambda e: (e.conexiones is None, e.objectid)).objectid
        for e in miembros:
            out[e.objectid] = (False, None) if e.objectid == canonico else (True, canonico)
    return out


def marcar_eventos_multisector(
    eventos: Iterable[EventoEntrada], excluir: set[int] | frozenset = frozenset()
) -> dict[int, tuple[str | None, int, bool]]:
    """objectid -> (clave, n_filas, es_canónico).  Clave = ``EPS|codigo``; canónico = menor objectid."""
    grupos: dict[str, list[int]] = defaultdict(list)
    out: dict[int, tuple[str | None, int, bool]] = {}
    for e in eventos:
        if e.codigo and e.eps and e.objectid not in excluir:
            grupos[f"{e.eps}|{e.codigo}"].append(e.objectid)
        else:
            out[e.objectid] = (None, 1, e.objectid not in excluir)
    for clave, ids in grupos.items():
        canonico = min(ids)
        for oid in ids:
            out[oid] = (clave, len(ids), oid == canonico)
    return out


# ---------------------------------------------------------------------------
# Referencias (percentiles medidos sobre los propios datos)
# ---------------------------------------------------------------------------
def calcular_referencias(
    eventos: Iterable[EventoEntrada], params: Params, ref_eps: dict[str, float] | None = None
) -> Referencias:
    eventos = list(eventos)
    dup = marcar_duplicados(eventos)
    unicos = [e for e in eventos if not dup[e.objectid][0]]
    refs = Referencias(ref_eps=dict(ref_eps or {}))

    por_eps: dict[str | None, list[int]] = defaultdict(list)
    n_eps: dict[str | None, int] = defaultdict(int)
    por_sector: dict[int, list[int]] = defaultdict(list)
    for e in unicos:
        n_eps[e.eps] += 1
        if e.conexiones is not None:
            por_eps[e.eps].append(e.conexiones)
            if e.sector_id is not None:
                por_sector[e.sector_id].append(e.conexiones)
    refs.n_eventos_eps = dict(n_eps)
    refs.p99_conexiones_eps = {eps: percentil(v, 0.99) for eps, v in por_eps.items()}
    for sid, v in por_sector.items():
        refs.n_sector[sid] = len(v)
        refs.mediana_sector[sid] = _mediana(v)

    # duraciones de cerrados plausibles (<= duracion_max_h), sin duplicados
    cerrados: dict[tuple, list[float]] = defaultdict(list)
    for e in unicos:
        if e.duracion_abierta or e.duracion_horas is None or e.duracion_horas > params.duracion_max_h:
            continue
        cerrados[(e.tipo, e.eps)].append(e.duracion_horas)
        cerrados[(e.tipo, None)].append(e.duracion_horas)
        cerrados[(None, None)].append(e.duracion_horas)
    for clave, v in cerrados.items():
        refs.n_cerrados[clave] = len(v)
        refs.p_vigencia_h[clave] = percentil(v, params.percentil_vigencia)
    for (tipo, eps), v in cerrados.items():
        if eps is None:
            refs.tope_duracion_abierto_h[tipo] = min(percentil(v, params.percentil_duracion), params.duracion_max_h)
    return refs


def _tope_duracion_abierto(refs: Referencias, tipo, params: Params) -> float:
    return refs.tope_duracion_abierto_h.get(tipo, refs.tope_duracion_abierto_h.get(None, params.duracion_max_h))


def _umbral_vigencia_dias(refs: Referencias, e: EventoEntrada, params: Params) -> float:
    p95 = None
    if refs.n_cerrados.get((e.tipo, e.eps), 0) >= params.min_cerrados_eps:
        p95 = refs.p_vigencia_h.get((e.tipo, e.eps))
    if p95 is None:
        p95 = refs.p_vigencia_h.get((e.tipo, None), refs.p_vigencia_h.get((None, None)))
    tipico_dias = max(1, math.ceil(p95 / 24)) if p95 is not None else 1
    return min(params.vigencia_max_dias, tipico_dias)


# ---------------------------------------------------------------------------
# Un evento, un juego de parámetros
# ---------------------------------------------------------------------------
def _evaluar(e: EventoEntrada, refs: Referencias, params: Params, ahora: datetime, dup: tuple[bool, int | None]) -> dict:
    flags: list[str] = []

    # --- conexiones -------------------------------------------------------
    tope = None
    if e.conexiones is None:
        calidad_con = "nula"
        flags.append("conexiones_nulas")
    else:
        topes = []
        ref = refs.ref_eps.get(e.eps)
        if ref:
            topes.append(params.tolerancia_referencia * ref)
        p99 = refs.p99_conexiones_eps.get(e.eps)
        if p99 and refs.n_eventos_eps.get(e.eps, 0) >= params.min_eventos_eps:
            topes.append(params.umbral_atipico * p99)
        if not topes:
            calidad_con = "sin_referencia"
            flags.append("sin_referencia")
        else:
            tope = min(topes)
            calidad_con = "atipica_alta" if e.conexiones > tope else "ok"
            if calidad_con == "atipica_alta":
                flags.append("conexiones_atipicas")
        if e.conexiones == 0:
            flags.append("conexiones_cero")
        sid = e.sector_id
        if (
            sid is not None
            and refs.n_sector.get(sid, 0) >= params.min_eventos_sector
            and e.conexiones >= params.piso_sector
            and e.conexiones > params.factor_sector * (refs.mediana_sector.get(sid) or 0)
        ):
            flags.append("conexiones_inusual_sector")  # informativo: no excluye

    atipica = calidad_con == "atipica_alta"
    conexiones_saneadas = None if (e.conexiones is None or atipica) else e.conexiones
    conexiones_acotadas = None
    if e.conexiones is not None:
        conexiones_acotadas = int(min(e.conexiones, tope)) if atipica else e.conexiones

    # --- vigencia y duración ---------------------------------------------
    edad_dias = (ahora - e.inicio).total_seconds() / 86400
    abierta = e.situacion == SITUACION_ABIERTA
    dur = None
    if e.inicio > ahora:
        vigencia = PROGRAMADO_FUTURO
        flags.append("programado_futuro")
    elif not abierta:
        vigencia = CERRADO
        if e.duracion_horas is not None and e.duracion_horas > params.duracion_max_h:
            flags.append("duracion_extrema_cerrado")
        elif e.duracion_horas is not None:
            dur = float(e.duracion_horas)
        else:
            flags.append("cerrado_sin_duracion")
    else:
        fin_vigente = e.fin is not None and e.fin > ahora
        umbral = _umbral_vigencia_dias(refs, e, params)
        vigente = edad_dias <= umbral or (fin_vigente and edad_dias <= params.vigencia_max_dias)
        vigencia = ACTIVO_VIGENTE if vigente else ABIERTO_ANTIGUO
        if not vigente:
            flags.append("abierto_antiguo")
        if e.fin is None:
            flags.append("abierto_sin_fin_estimado")
        else:
            horas = (min(ahora, e.fin) - e.inicio).total_seconds() / 3600
            if horas < 0:
                flags.append("duracion_negativa")
            elif vigente:
                dur = horas
            elif horas <= _tope_duracion_abierto(refs, e.tipo, params):
                dur = horas
            else:
                flags.append("duracion_abierta_implausible")

    impacto = None
    impacto_acotado = None
    if dur is not None and conexiones_saneadas is not None:
        impacto = conexiones_saneadas * dur
    if dur is not None and conexiones_acotadas is not None:
        impacto_acotado = conexiones_acotadas * dur

    # --- calidad del impacto (prioridad documentada) -----------------------
    if dup[0]:
        calidad = "duplicado"
        impacto = None
        impacto_acotado = None
        flags.append("duplicado")
    elif atipica:
        calidad = "excluido_atipico"
    elif e.conexiones is None:
        calidad = "parcial_sin_conexiones"
    elif dur is None:
        calidad = "parcial_sin_duracion"
    elif e.geo_no_confiable:
        calidad = "excluido_geo_no_confiable"
        flags.append("sector_geo_no_confiable")
    else:
        calidad = "completo"

    return {
        "vigencia": vigencia,
        "edad_dias": round(edad_dias, 4),
        "calidad_conexiones": calidad_con,
        "conexiones_saneadas": conexiones_saneadas,
        "conexiones_acotadas": conexiones_acotadas,
        "tope_conexiones": None if tope is None else float(tope),
        "duracion_saneada_h": dur,
        "impacto_saneado": impacto,
        "impacto_acotado": impacto_acotado,
        "calidad_impacto": calidad,
        "apto_ranking_eps": calidad in ("completo", "excluido_geo_no_confiable"),
        "apto_ranking_espacial": calidad == "completo",
        "flags": sorted(set(flags)),
    }


def sanear_evento(
    e: EventoEntrada,
    refs: Referencias,
    params: Params,
    ahora: datetime,
    dup: tuple[bool, int | None] = (False, None),
) -> dict:
    return _evaluar(e, refs, params, ahora, dup)


def sanear_lote(
    eventos: Iterable[EventoEntrada],
    params: Params,
    ahora: datetime,
    ref_eps: dict[str, float] | None,
    params_sens: Params | None = None,
) -> list[dict]:
    """Saneamiento de todo el conjunto: resultado primario + (opcional) variante ``sens``.

    Las referencias (P99 de la EPS, percentiles de duración) se calculan una vez sobre el conjunto sin
    duplicados con ``params`` (los umbrales de sensibilidad solo cambian la decisión, no la referencia,
    salvo ``duracion_max_h``/percentiles si se cambian en ``params_sens``: en ese caso se recalculan).
    """
    eventos = sorted(eventos, key=lambda e: e.objectid)
    dup = marcar_duplicados(eventos)
    multi = marcar_eventos_multisector(eventos, excluir={o for o, (d, _) in dup.items() if d})
    refs = calcular_referencias(eventos, params, ref_eps)
    refs_sens = refs
    if params_sens is not None and (
        params_sens.duracion_max_h != params.duracion_max_h
        or params_sens.percentil_duracion != params.percentil_duracion
        or params_sens.percentil_vigencia != params.percentil_vigencia
    ):
        refs_sens = calcular_referencias(eventos, params_sens, ref_eps)

    out = []
    for e in eventos:
        d = dup[e.objectid]
        r = _evaluar(e, refs, params, ahora, d)
        clave, n, canonico = multi[e.objectid]
        r.update(
            objectid=e.objectid,
            es_duplicado=d[0],
            duplicado_de=d[1],
            evento_clave=clave,
            n_filas_evento=n,
            es_canonico_evento=canonico and not d[0],
            geo_no_confiable=e.geo_no_confiable,
        )
        if clave and n > 1:
            r["flags"] = sorted({*r["flags"], "evento_multisector"})
        if params_sens is not None:
            s = _evaluar(e, refs_sens, params_sens, ahora, d)
            r["sens"] = {
                k: s[k]
                for k in (
                    "vigencia", "calidad_conexiones", "conexiones_saneadas", "tope_conexiones",
                    "duracion_saneada_h", "impacto_saneado", "impacto_acotado", "calidad_impacto",
                )
            }
        out.append(r)
    return out
