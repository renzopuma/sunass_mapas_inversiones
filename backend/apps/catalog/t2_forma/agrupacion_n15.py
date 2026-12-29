"""Agrupación compacta del nivel N1.5 sobre los N2 existentes (propuesta N15).

Para cada N1 (eje, prof. 3) se agrupan sus N2 con una aglomeración jerárquica
con restricción de contigüidad. N1 y N2 no cambian; el nuevo N1.5 es la unión
exacta de sus N2 (``unary_union`` una sola vez, sin ``set_precision`` ni
reparaciones).

Criterio de fusión (par adyacente de menor costo en cada paso)::

    costo = (w_f * dF / F_N1 + w_s * dS / S_N1) * (pp_ref / max(PP_union, 1e-3)) ** lam

* ``dF`` = ΔSSE de Ward físico, ``n_a n_b / (n_a + n_b) * ||mu_a - mu_b||^2`` con
  ``mu = Sq / n_px`` (idéntico a ``SSE(A∪B) - SSE(A) - SSE(B)`` con
  ``SSE = ΣQ4 - Σ(Sq^2)/n_px``). ``F_N1`` es el SSE físico total del N1 (en las
  mismas unidades), de modo que ``dF / F_N1`` es adimensional.
* ``dS`` = ΔSSE de Ward social, mismas fórmulas con la media social por N2.
  ``S_N1`` es el SSE social total del N1.
* ``w_f`` + ``w_s`` = 1; por defecto 0,5/0,5. Es la elección coherente con
  ``r2_nivel.parquet`` donde ``R2_total = (R2_fisico + R2_social) / 2``; el peso
  que usó el runner para dividir no está documentado (``arbol.py`` usa un ``w``
  interno), por eso es configurable.
* El factor de forma penaliza uniones poco compactas. ``PP_union`` se obtiene
  sin construir geometrías: el área es aditiva y el perímetro es
  ``P_a + P_b - 2 L_ab`` (``L_ab`` = frontera compartida medida en Albers).

Validez de una fusión (parada por umbral, no K fijo):

1. fase estricta: ``n_N2(union) <= max_n2`` y ``PP_union >= pp_min``;
2. fase de rescate (solo si la estricta no tiene candidatos): ``n_N2 <= max_n2``,
   el menor PP de los dos grupos es ``< pp_min`` y ``PP_union`` lo mejora
   estrictamente.

El proceso termina cuando ninguna fase tiene fusión válida.

Medias sociales: ``arbol.parquet`` guarda ``sse_social`` por nodo pero no la suma
social ``soc`` ni ``soc2``. Se reconstruye la media social de cada N2 como el
promedio simple de ``sqrt(12)*(p-0,5)`` de sus hojas (``percentiles_N.parquet`` y
``hoja_nodo.parquet``), ponderando las hojas por igual; el SSE interno de cada N2
sí es el exacto del árbol. Es una aproximación solo de la parte *entre N2* del SSE
social; se valida contra ``r2_nivel.parquet`` (ver informe).
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence
from zipfile import ZipFile

import numpy as np
import pyarrow.parquet as pq
from shapely import get_parts, unary_union
from shapely.ops import transform

from .derivacion import (
    _TO_AREA,
    T2Artifact,
    _as_multipolygon,
    _planar_area_m2,
)

SQRT12 = math.sqrt(12.0)


# --------------------------------------------------------------------------
# Parámetros y estructuras
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Params:
    max_n2: int = 6
    pp_min: float = 0.10
    lam: float = 4.0
    pp_ref: float = 0.35
    w_fisico: float = 0.5  # w_social = 1 - w_fisico
    min_shared_m: float = 1e-6  # frontera compartida mínima para ser adyacente
    # Solo modo región->N1 (k_objetivo). Fracción mínima de N2 de la región por N1; 0 = sin cota (defecto).
    # Mientras exista un grupo por debajo de la cota solo se consideran fusiones que lo incluyan,
    # y primero las de dos grupos pequeños entre sí. No garantiza la cota si K se alcanza antes.
    min_frac_n2: float = 0.0

    @property
    def w_social(self) -> float:
        return 1.0 - self.w_fisico

    def tag(self) -> str:
        return f"max{self.max_n2}_pp{self.pp_min:g}_lam{self.lam:g}_ref{self.pp_ref:g}_wf{self.w_fisico:g}"


@dataclass
class N2Stats:
    """Estadísticos aditivos de un N2 (regular o promovido)."""

    id: str
    n_px: int
    pob: int
    n_ccpp: int
    n_hojas: int
    sq: tuple[int, ...]  # suma por dimensión (Python int, exacto)
    q4: tuple[int, ...]
    sse_social: float  # exacto del árbol (interno al N2)
    mu_social: float  # aproximada (ver docstring del módulo)


@dataclass
class Grupo:
    """Grupo de N2 durante la aglomeración."""

    miembros: tuple[str, ...]
    n_px: int
    sq: tuple[int, ...]
    soc: float  # n_px * mu_social acumulado
    area: float  # m2 Albers
    perim: float  # m Albers (perímetro de la unión)

    @property
    def pp(self) -> float:
        return pp_de(self.area, self.perim)


def pp_de(area: float, perim: float) -> float:
    return 4.0 * math.pi * area / (perim * perim) if perim > 0 else 0.0


# --------------------------------------------------------------------------
# Lectura de estadísticos
# --------------------------------------------------------------------------
def leer_arbol_stats(zip_path: str | Path) -> dict[str, dict[str, Any]]:
    """Filas de ``arbol.parquet`` con Sq/Q4 (lectura única, como datos)."""

    cols = ["id_nodo", "padre", "profundidad", "n_px", "pob", "n_ccpp", "n_hojas", "terminal",
            "n_hijos", "area_m2", "sse_fisico", "sse_social", "Sq", "Q4"]
    with ZipFile(zip_path) as zf, zf.open("arbol.parquet") as fh:
        rows = pq.read_table(fh, columns=cols).to_pylist()
    return {str(r["id_nodo"]): r for r in rows}


def leer_percentiles_y_hojas(zip_path: str | Path) -> tuple[dict[str, float], dict[str, str], dict[str, str]]:
    """``p`` por hoja, hoja->N2 regular (prof. 5) y hoja->N1.5 (prof. 4)."""

    with ZipFile(zip_path) as zf:
        with zf.open("percentiles_N.parquet") as fh:
            p = {str(r["id_hoja"]): float(r["p"]) for r in pq.read_table(fh).to_pylist()}
        with zf.open("hoja_nodo.parquet") as fh:
            rows = pq.read_table(fh, columns=["id_hoja", "profundidad", "id_nodo"]).to_pylist()
    h5 = {str(r["id_hoja"]): str(r["id_nodo"]) for r in rows if int(r["profundidad"]) == 5}
    h4 = {str(r["id_hoja"]): str(r["id_nodo"]) for r in rows if int(r["profundidad"]) == 4}
    return p, h5, h4


def construir_stats_n2(artifact: T2Artifact, zip_path: str | Path) -> dict[str, N2Stats]:
    """Estadísticos por N2 (regular o promovido). El promovido hereda los de su N1.5 terminal."""

    arbol = leer_arbol_stats(zip_path)
    p, h5, h4 = leer_percentiles_y_hojas(zip_path)
    c_por_n2: dict[str, list[float]] = {}
    for hoja, n2 in h5.items():
        c_por_n2.setdefault(n2, []).append(SQRT12 * (p[hoja] - 0.5))
    for hoja, n15 in h4.items():
        # solo hojas de N1.5 terminales (los no terminales llegan a prof. 5)
        if hoja not in h5:
            c_por_n2.setdefault(f"{n15}.1", []).append(SQRT12 * (p[hoja] - 0.5))
    stats: dict[str, N2Stats] = {}
    for n2_id, node in artifact.nodes["n2"].items():
        fuente = arbol[node.padre_id] if node.es_terminal_promovido else arbol[n2_id]
        cs = c_por_n2.get(n2_id)
        if not cs:
            raise ValueError(f"N2 sin hojas con percentil: {n2_id}")
        stats[n2_id] = N2Stats(
            id=n2_id,
            n_px=int(fuente["n_px"]),
            pob=int(fuente["pob"]),
            n_ccpp=int(fuente["n_ccpp"]),
            n_hojas=int(fuente["n_hojas"]),
            sq=tuple(int(v) for v in fuente["Sq"]),
            q4=tuple(int(v) for v in fuente["Q4"]),
            sse_social=float(fuente["sse_social"]),
            mu_social=float(sum(cs) / len(cs)),
        )
    return stats


def sse_fisico_bruto(n_px: int, sq: Sequence[int], q4: Sequence[int]) -> float:
    """SSE físico en unidades brutas: ΣQ4 − Σ(Sq²)/n (aritmética entera exacta)."""

    if n_px <= 0:
        return 0.0
    num = n_px * sum(q4) - sum(int(s) * int(s) for s in sq)
    return max(0.0, num / n_px)


def sse_social_grupo(stats: Iterable[N2Stats]) -> float:
    """SSE social de una unión: interno exacto de cada N2 + componente entre medias."""

    items = list(stats)
    n = sum(s.n_px for s in items)
    if n == 0:
        return 0.0
    interno = sum(s.sse_social for s in items)
    mu = sum(s.n_px * s.mu_social for s in items) / n
    return interno + sum(s.n_px * (s.mu_social - mu) ** 2 for s in items)


# --------------------------------------------------------------------------
# Geometría: proyección, adyacencia y propiedades
# --------------------------------------------------------------------------
def _proyectar(geom: Any) -> Any:
    return transform(_TO_AREA.transform, geom)


@dataclass
class GeoN2:
    id: str
    geom: Any  # EPSG:4326 derivada
    proj: Any  # Albers
    area: float
    perim: float
    borde: Any = None  # frontera (líneas) en Albers; la frontera compartida se mide línea-línea


def preparar_geo(ids: Iterable[str], geoms: dict[str, Any]) -> dict[str, GeoN2]:
    out: dict[str, GeoN2] = {}
    for i in ids:
        pr = _proyectar(geoms[i])
        out[i] = GeoN2(i, geoms[i], pr, float(pr.area), float(pr.length), pr.boundary)
    return out


def construir_adyacencia(geo: dict[str, GeoN2], min_shared_m: float = 1e-6) -> tuple[dict[tuple[str, str], float], set[tuple[str, str]]]:
    """Aristas ``(a, b)`` con ``a < b`` y longitud compartida (m, Albers).

    Las islas (componentes sin vecino) se conectan al N2 más cercano con
    longitud 0 y se devuelven en el segundo conjunto (``artificiales``).
    """

    ids = sorted(geo)
    aristas: dict[tuple[str, str], float] = {}
    for i, a in enumerate(ids):
        ga = geo[a].borde
        for b in ids[i + 1:]:
            gb = geo[b].borde
            if not ga.intersects(gb):
                continue
            # línea-línea: más robusto que el solape de áreas con geometrías de alta resolución
            largo = float(ga.intersection(gb).length)
            if largo > min_shared_m:
                aristas[(a, b)] = largo
    artificiales: set[tuple[str, str]] = set()
    # conectar componentes
    while True:
        comp = _componentes(ids, aristas)
        if len(comp) <= 1:
            break
        base = comp[0]
        mejor = None
        for otra in comp[1:]:
            for a in base:
                for b in otra:
                    d = geo[a].geom.distance(geo[b].geom)
                    clave = (d, min(a, b), max(a, b))
                    if mejor is None or clave < mejor:
                        mejor = clave
        _, a, b = mejor
        aristas[(a, b)] = 0.0
        artificiales.add((a, b))
    return aristas, artificiales


def _componentes(ids: Sequence[str], aristas: dict[tuple[str, str], float]) -> list[list[str]]:
    vecinos: dict[str, list[str]] = {i: [] for i in ids}
    for a, b in aristas:
        vecinos[a].append(b)
        vecinos[b].append(a)
    vistos: set[str] = set()
    comps: list[list[str]] = []
    for i in ids:
        if i in vistos:
            continue
        pila, comp = [i], []
        vistos.add(i)
        while pila:
            x = pila.pop()
            comp.append(x)
            for y in vecinos[x]:
                if y not in vistos:
                    vistos.add(y)
                    pila.append(y)
        comps.append(sorted(comp))
    return sorted(comps, key=lambda c: c[0])


# --------------------------------------------------------------------------
# Aglomeración por N1
# --------------------------------------------------------------------------
def _ward_fisico(na: int, sa: Sequence[int], nb: int, sb: Sequence[int]) -> float:
    # n_a n_b/(n_a+n_b) * ||mu_a - mu_b||^2, con enteros exactos
    # ||mu_a-mu_b||^2 = Σ (sa*nb - sb*na)^2 / (na*nb)^2
    num = sum((x * nb - y * na) ** 2 for x, y in zip(sa, sb))
    return num / (na * nb * (na + nb))


def agrupar_n1(
    n2_ids: Sequence[str],
    stats: dict[str, N2Stats],
    geo: dict[str, GeoN2],
    aristas: dict[tuple[str, str], float],
    params: Params,
    k_objetivo: int | None = None,
) -> list[tuple[str, ...]]:
    """Agrupa los N2 de un N1. Devuelve grupos (tuplas ordenadas), ordenados por su menor N2.

    Con ``k_objetivo`` (modo región -> N1) la parada es K grupos: sin tope de tamaño ni
    ``pp_min``; se fusiona siempre el par adyacente de menor costo.
    """

    ids = sorted(n2_ids)
    # totales del N1 para normalizar (mismas unidades que dF y dS)
    n_tot = sum(stats[i].n_px for i in ids)
    sq_tot = tuple(sum(stats[i].sq[d] for i in ids) for d in range(len(stats[ids[0]].sq)))
    q4_tot = sum(sum(stats[i].q4) for i in ids)
    f_tot = max(sse_fisico_bruto(n_tot, sq_tot, [q4_tot]), 1e-30)
    s_tot = max(sse_social_grupo(stats[i] for i in ids), 1e-30)

    grupos: dict[int, Grupo] = {}
    for k, i in enumerate(ids):
        st, g = stats[i], geo[i]
        grupos[k] = Grupo((i,), st.n_px, st.sq, st.n_px * st.mu_social, g.area, g.perim)
    indice = {i: k for k, i in enumerate(ids)}
    # frontera compartida entre grupos (id de grupo -> id de grupo -> metros)
    front: dict[int, dict[int, float]] = {k: {} for k in grupos}
    for (a, b), largo in aristas.items():
        if a in indice and b in indice:
            ka, kb = indice[a], indice[b]
            front[ka][kb] = front[ka].get(kb, 0.0) + largo
            front[kb][ka] = front[kb].get(ka, 0.0) + largo

    umbral_min = math.ceil(params.min_frac_n2 * len(ids)) if params.min_frac_n2 > 0 else 0

    def evaluar(ka: int, kb: int) -> tuple[float, float, float, int]:
        a, b = grupos[ka], grupos[kb]
        n = a.n_px + b.n_px
        d_f = _ward_fisico(a.n_px, a.sq, b.n_px, b.sq) / f_tot
        ma, mb = a.soc / a.n_px, b.soc / b.n_px
        d_s = a.n_px * b.n_px / n * (ma - mb) ** 2 / s_tot
        area = a.area + b.area
        perim = a.perim + b.perim - 2.0 * front[ka][kb]
        pp = pp_de(area, perim)
        forma = (params.pp_ref / max(pp, 1e-3)) ** params.lam
        costo = (params.w_fisico * d_f + params.w_social * d_s) * forma
        return costo, pp, perim, len(a.miembros) + len(b.miembros)

    while True:
        if k_objetivo is not None and len(grupos) <= k_objetivo:
            break
        mejor_estricto = None
        mejor_rescate = None
        peq = {k for k, g in grupos.items() if len(g.miembros) < umbral_min} if k_objetivo is not None else set()
        for ka in sorted(grupos):
            for kb in sorted(front[ka]):
                if kb <= ka:
                    continue
                costo, pp, _perim, tam = evaluar(ka, kb)
                if k_objetivo is None and tam > params.max_n2:
                    continue
                if peq and ka not in peq and kb not in peq:
                    continue
                tier = 0 if (ka in peq and kb in peq) else 1  # pequeño+pequeño antes que pequeño+grande
                clave = (tier, costo, grupos[ka].miembros[0], grupos[kb].miembros[0])
                if k_objetivo is not None or pp >= params.pp_min:
                    if mejor_estricto is None or clave < mejor_estricto[0]:
                        mejor_estricto = (clave, ka, kb)
                else:
                    pmin = min(grupos[ka].pp, grupos[kb].pp)
                    if pmin < params.pp_min and pp > pmin:
                        if mejor_rescate is None or clave < mejor_rescate[0]:
                            mejor_rescate = (clave, ka, kb)
        elegido = mejor_estricto or mejor_rescate
        if elegido is None:
            break
        _, ka, kb = elegido
        a, b = grupos[ka], grupos[kb]
        nuevo = Grupo(
            tuple(sorted(a.miembros + b.miembros)),
            a.n_px + b.n_px,
            tuple(x + y for x, y in zip(a.sq, b.sq)),
            a.soc + b.soc,
            a.area + b.area,
            a.perim + b.perim - 2.0 * front[ka][kb],
        )
        # fusionar b en a (conserva la clave ka); actualizar fronteras
        grupos[ka] = nuevo
        del grupos[kb]
        for kc, largo in front[kb].items():
            if kc == ka:
                continue
            front[ka][kc] = front[ka].get(kc, 0.0) + largo
            front[kc][ka] = front[ka][kc]
            del front[kc][kb]
        front[ka].pop(kb, None)
        del front[kb]
    return sorted((g.miembros for g in grupos.values()), key=lambda m: m[0])


# --------------------------------------------------------------------------
# Ejecución sobre la jerarquía
# --------------------------------------------------------------------------
ID_PREFIJO = "G"  # nuevo id = <id_n1>.<ID_PREFIJO><k>; evita colisión con ids de geo_prof_4 (<id_n1>.<k>)


@dataclass
class Resultado:
    params: Params
    grupos: dict[str, tuple[str, ...]]  # id nuevo -> N2 miembros
    n1_de: dict[str, str]  # id nuevo -> N1
    n2_a_nuevo: dict[str, str]
    artificiales: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # por N1


ID_PREFIJO_N1 = "G"  # nuevo N1 = <REGION>_<ID_PREFIJO_N1><k>; evita colisión con <REGION>_<k> de geo_prof_3


def agrupar_regiones(
    region_de_n2: dict[str, str],
    stats: dict[str, N2Stats],
    geoms: dict[str, Any],
    params_n1: Params = Params(),
    k_n1: int = 5,
    regiones: Iterable[str] | None = None,
    geo_cache: dict[str, GeoN2] | None = None,
) -> Resultado:
    """Agrupa los N2 de cada región en exactamente ``k_n1`` N1 contiguos (K como parada).

    ``Resultado.grupos`` = N1 nuevo -> N2; ``n1_de`` = N1 nuevo -> región.
    """

    por_region: dict[str, list[str]] = {}
    for n2, reg in region_de_n2.items():
        por_region.setdefault(reg, []).append(n2)
    objetivo = sorted(por_region) if regiones is None else sorted(set(regiones))
    res = Resultado(params_n1, {}, {}, {})
    for reg in objetivo:
        ids = sorted(por_region[reg])
        geo = {i: geo_cache[i] for i in ids} if geo_cache is not None else preparar_geo(ids, geoms)
        aristas, art = construir_adyacencia(geo, params_n1.min_shared_m)
        if art:
            res.artificiales[reg] = sorted(art)
        grupos = agrupar_n1(ids, stats, geo, aristas, params_n1, k_objetivo=k_n1)
        if len(grupos) != k_n1:
            raise ValueError(f"{reg}: {len(grupos)} grupos != {k_n1}")
        for k, miembros in enumerate(grupos, start=1):
            nid = f"{reg}_{ID_PREFIJO_N1}{k}"
            res.grupos[nid] = miembros
            res.n1_de[nid] = reg
            for m in miembros:
                res.n2_a_nuevo[m] = nid
    return res


def agrupar_jerarquia(
    n1_de_n2: dict[str, str],
    stats: dict[str, N2Stats],
    geoms: dict[str, Any],
    params: Params = Params(),
    n1_ids: Iterable[str] | None = None,
    geo_cache: dict[str, GeoN2] | None = None,
) -> Resultado:
    """Agrupa los N2 de cada N1 (``n1_de_n2``: N2 -> N1), determinista e independiente por N1."""

    por_n1: dict[str, list[str]] = {}
    for n2, n1 in n1_de_n2.items():
        por_n1.setdefault(n1, []).append(n2)
    objetivo = sorted(por_n1) if n1_ids is None else sorted(set(n1_ids))
    res = Resultado(params, {}, {}, {})
    for n1 in objetivo:
        ids = sorted(por_n1[n1])
        if geo_cache is not None:
            geo = {i: geo_cache[i] for i in ids}
        else:
            geo = preparar_geo(ids, geoms)
        aristas, art = construir_adyacencia(geo, params.min_shared_m)
        if art:
            res.artificiales[n1] = sorted(art)
        for k, miembros in enumerate(agrupar_n1(ids, stats, geo, aristas, params), start=1):
            nid = f"{n1}.{ID_PREFIJO}{k}"
            res.grupos[nid] = miembros
            res.n1_de[nid] = n1
            for m in miembros:
                res.n2_a_nuevo[m] = nid
    return res


def flujo_completo(
    region_de_n2: dict[str, str],
    n1_original_de_n2: dict[str, str],
    stats: dict[str, N2Stats],
    geoms: dict[str, Any],
    params_n1: Params,
    params_n15: Params,
    n1_original: bool = False,
    regiones: Iterable[str] | None = None,
    geo_cache: dict[str, GeoN2] | None = None,
) -> tuple[Resultado, Resultado]:
    """Región -> N1 -> N1.5. Con ``n1_original=True`` conserva los N1 del runner (flag de comparación).

    Devuelve ``(res_n1, res_n15)``; ``res_n15.n1_de`` apunta al id de N1 usado.
    """

    sel = None if regiones is None else set(regiones)
    if n1_original:
        res1 = Resultado(params_n1, {}, {}, {})
        tmp: dict[str, list[str]] = {}
        for n2, n1 in n1_original_de_n2.items():
            if sel is None or region_de_n2[n2] in sel:
                tmp.setdefault(n1, []).append(n2)
        for n1, ms in tmp.items():
            res1.grupos[n1] = tuple(sorted(ms))
            res1.n1_de[n1] = region_de_n2[ms[0]]
            for m in ms:
                res1.n2_a_nuevo[m] = n1
    else:
        res1 = agrupar_regiones(region_de_n2, stats, geoms, params_n1, 5, regiones, geo_cache)
    res15 = agrupar_jerarquia(res1.n2_a_nuevo, stats, geoms, params_n15, geo_cache=geo_cache)
    return res1, res15


def geometria_grupo(miembros: Iterable[str], geoms: dict[str, Any]) -> Any:
    """Unión exacta de las geometrías derivadas de los N2 (una sola llamada)."""

    return _as_multipolygon(unary_union([geoms[m] for m in miembros]))


def propiedades_grupo(miembros: Sequence[str], stats: dict[str, N2Stats], geom: Any) -> dict[str, Any]:
    proj = _proyectar(geom)
    area, perim = float(proj.area), float(proj.length)
    hull = float(proj.convex_hull.area)
    items = [stats[m] for m in miembros]
    n_px = sum(s.n_px for s in items)
    sq = [sum(s.sq[d] for s in items) for d in range(len(items[0].sq))]
    q4 = [sum(s.q4[d] for s in items) for d in range(len(items[0].q4))]
    return {
        "n_n2": len(items),
        "pob": sum(s.pob for s in items),
        "n_hojas": sum(s.n_hojas for s in items),
        "n_ccpp": sum(s.n_ccpp for s in items),
        "n_px": n_px,
        "area_km2": area / 1e6,
        "polsby_popper": pp_de(area, perim),
        "solidez": area / hull if hull else 0.0,
        "n_partes": len(get_parts(geom)),
        "sse_fisico_bruto": sse_fisico_bruto(n_px, sq, q4),
        "sse_social": sse_social_grupo(items),
    }


def r2_nivel(
    particion: Iterable[Sequence[str]],
    stats: dict[str, N2Stats],
    raiz_fisico_bruto: float,
    raiz_social: float,
) -> dict[str, float]:
    """R² nacional de una partición de los N2 en grupos: 1 - ΣSSE_grupos / SSE_raíz.

    ``R2_total`` = media simple de R² físico y social (así es en ``r2_nivel.parquet``).
    """

    sf = ss = 0.0
    for miembros in particion:
        items = [stats[m] for m in miembros]
        n_px = sum(s.n_px for s in items)
        sq = [sum(s.sq[d] for s in items) for d in range(len(items[0].sq))]
        q4 = [sum(s.q4[d] for s in items) for d in range(len(items[0].q4))]
        sf += sse_fisico_bruto(n_px, sq, q4)
        ss += sse_social_grupo(items)
    r_f, r_s = 1.0 - sf / raiz_fisico_bruto, 1.0 - ss / raiz_social
    return {"R2_fisico": r_f, "R2_social": r_s, "R2_total": 0.5 * (r_f + r_s), "sse_social_suma": ss}


def escribir_csv(path: str | Path, filas: Iterable[tuple[str, str, str, str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["id_n2", "n1_5_original", "n1_5_nuevo", "n1"])
        w.writerows(sorted(filas))


def escribir_csv_n1_n15(path: str | Path, filas: Iterable[tuple[str, ...]]) -> None:
    """Equivalencias de la fase N1+N1.5: N2 -> N1 original -> N1 nuevo -> N1.5 original -> N1.5 nuevo."""

    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["id_n2", "region", "n1_original", "n1_nuevo", "n1_5_original", "n1_5_nuevo"])
        w.writerows(sorted(filas))
