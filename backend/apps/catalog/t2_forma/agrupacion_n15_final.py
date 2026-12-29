"""Método final de agrupación N2 -> N1.5: Leiden por N1 + tope de N2 + refinamiento por intercambio.

N1 (eje del runner) y N2 no cambian. Dentro de cada N1:

1. Grafo de contigüidad de los N2 (`agrupacion_n15.construir_adyacencia`; islas conectadas y marcadas).
2. Afinidad entre vecinos ``exp(-d²/2σ²) · L_ij/L̄`` con ``d`` = distancia euclídea en el espacio
   [físico 128-d estandarizado global + PCA (≥90 % de la varianza) | social], 0,5/0,5, y ``L_ij`` = frontera compartida.
3. Comunidades con Leiden (``leidenalg``, semilla fija) y búsqueda binaria de la resolución para obtener K
   comunidades; K por N1 = el de la línea base C (``calcular_k_base``), es decir 446 en total.
   Si ``leidenalg``/``igraph`` no están instalados se usa un Louvain propio, determinista, en numpy
   (``motor="auto"``); da particiones casi idénticas (ver informe) pero no iguales.
4. Tope ``max_n2``: mientras haya un grupo con más de ``max_n2`` N2, se mueve el N2 de frontera cuyo traslado
   a un vecino con cupo menos empeora J (conservando la conexidad del origen); si ningún movimiento es posible
   el grupo se divide en dos (Leiden K=2 sobre su subgrafo; bisección por centroides si falla). Cada división
   suma un N1.5 (se reporta en el diagnóstico).
5. Refinamiento por intercambio: se mueve un N2 de frontera a un grupo vecino si baja
   ``J = ΣSS/SS_tot + mu · media_g(1 − PP_g)`` (SS en el espacio crudo físico+social de la línea base,
   normalizado por el SSE del N1), respetando tope y conexidad; hasta ``max_pasadas`` pasadas.
6. N1.5 = unión exacta de sus N2 (``unary_union`` una vez). IDs ``<ID_N1>.G<k>``, k por el menor id de N2.

No hay reparación iterativa de geometrías ni ``set_precision``: todo el método opera sobre el grafo.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import numpy as np
import shapely
from shapely import unary_union

from . import agrupacion_n15 as A

ID_PREFIJO_FINAL = "G"  # id = <ID_N1>.G<k>


# --------------------------------------------------------------------------- parámetros
@dataclass(frozen=True)
class ParamsFinal:
    metodo: str = "leiden"
    max_n2: int | None = 8  # None = sin tope
    mu: float | None = 8.0  # None = sin refinamiento (barrido {2,5,8}: ver INFORME_AGRUPACION_N15_FINAL.md)
    semilla: int = 0
    w_fisico: float = 0.5
    var_pca: float = 0.90
    motor: str = "auto"  # "auto" | "leidenalg" | "louvain_propio"
    max_pasadas: int = 50
    nu: float = 0.0  # peso de la convexidad: J += nu * media_g(1 − solidez_g); 0 = método anterior, idéntico
    xi: float = 0.0  # entrelazamiento entre hermanos: J += xi * Σ_{a<b} área(hull_a ∩ hull_b) / área del N1; 0 = desactivado
    k_base: A.Params = field(default_factory=lambda: A.Params(max_n2=8, pp_min=0.10, lam=4.0))

    def __post_init__(self):
        if self.metodo != "leiden":
            raise ValueError("solo metodo='leiden' (motor: leidenalg o Louvain propio)")
        if self.motor not in ("auto", "leidenalg", "louvain_propio"):
            raise ValueError(f"motor desconocido: {self.motor}")


def motor_disponible() -> bool:
    try:
        import igraph  # noqa: F401
        import leidenalg  # noqa: F401
        return True
    except ImportError:
        return False


def _motor_efectivo(p: ParamsFinal) -> str:
    if p.motor == "auto":
        return "leidenalg" if motor_disponible() else "louvain_propio"
    if p.motor == "leidenalg" and not motor_disponible():
        raise ImportError("motor='leidenalg' requiere igraph y leidenalg (ver requirements_experimentos.txt)")
    return p.motor


# --------------------------------------------------------------------------- espacio de features
@dataclass
class Espacio:
    media: np.ndarray
    desv: np.ndarray
    vec: np.ndarray  # (D, r)
    r: int
    var_explicada: float

    def proyectar(self, mu: np.ndarray) -> np.ndarray:
        return ((mu - self.media) / self.desv) @ self.vec


def construir_espacio(stats: dict[str, A.N2Stats], var_min: float = 0.90) -> Espacio:
    """Estandarización por dimensión y PCA global (ponderados por n_px) sobre todos los N2 recibidos."""

    ids = sorted(stats)
    n = np.array([stats[i].n_px for i in ids], float)
    mu = np.array([np.array(stats[i].sq, float) / stats[i].n_px for i in ids])
    w = n / n.sum()
    m = w @ mu
    s = np.sqrt(w @ (mu - m) ** 2)
    s[s == 0] = 1.0
    z = (mu - m) / s
    val, vec = np.linalg.eigh((z * w[:, None]).T @ z)
    o = np.argsort(val)[::-1]
    val, vec = val[o], vec[:, o]
    cum = np.cumsum(val) / val.sum()
    r = int(np.searchsorted(cum, var_min) + 1)
    return Espacio(m, s, vec[:, :r], r, float(cum[r - 1]))


# --------------------------------------------------------------------------- contexto por N1
@dataclass
class CtxN1:
    n1: str
    ids: list[str]
    n: int
    W: np.ndarray
    L: np.ndarray
    art: list
    area: np.ndarray
    perim: np.ndarray
    xy: np.ndarray
    npx: np.ndarray
    f_raw: np.ndarray
    f_std: np.ndarray
    hv: list | None = None  # vértices de la envolvente convexa (Albers) de cada N2: la envolvente de un grupo sale de ellos
    _memo: dict = field(default_factory=dict, repr=False)

    def hull(self, idx):
        """Envolvente convexa (Albers) de la unión de los N2 idx: es la de los vértices de sus envolventes (exacto)."""
        k = tuple(sorted(int(x) for x in idx))
        h = self._memo.get(k)
        if h is None:
            h = shapely.convex_hull(shapely.multipoints(np.vstack([self.hv[i] for i in k])))
            self._memo[k] = h
        return h

    def solidez(self, idx) -> float:
        """área / área de la envolvente convexa del grupo (plano métrico)."""
        a = float(self.area[list(idx)].sum())
        ha = float(shapely.area(self.hull(idx)))
        return min(1.0, a / ha) if ha > 0 else 1.0

    def solape_hulls(self, ia, ib) -> float:
        """área(hull_a ∩ hull_b) / área total del N1 (memoizado)."""
        ka, kb = tuple(sorted(int(x) for x in ia)), tuple(sorted(int(x) for x in ib))
        k = ("o",) + ((ka, kb) if ka <= kb else (kb, ka))
        v = self._memo.get(k)
        if v is None:
            v = float(shapely.area(shapely.intersection(self.hull(ia), self.hull(ib)))) / float(self.area.sum())
            self._memo[k] = v
        return v

    def comps(self, idx) -> list[list[int]]:
        pend = set(int(x) for x in idx)
        out = []
        while pend:
            s = min(pend)
            comp, pila = [], [s]
            pend.discard(s)
            while pila:
                x = pila.pop()
                comp.append(x)
                for y in np.nonzero(self.W[x])[0]:
                    if int(y) in pend:
                        pend.discard(int(y))
                        pila.append(int(y))
            out.append(sorted(comp))
        return sorted(out, key=lambda c: c[0])

    def conexo(self, idx) -> bool:
        return len(self.comps(idx)) <= 1

    def pp(self, idx) -> float:
        idx = list(idx)
        a = self.area[idx].sum()
        p = self.perim[idx].sum() - self.L[np.ix_(idx, idx)].sum()
        return A.pp_de(float(a), float(p))

    def ss(self, idx, feat) -> float:
        idx = list(idx)
        w = self.npx[idx]
        f = feat[idx]
        mu = (w[:, None] * f).sum(0) / w.sum()
        return float((w[:, None] * (f - mu) ** 2).sum())


def construir_ctx(n1: str, ids: Sequence[str], stats: dict[str, A.N2Stats], geo: dict[str, A.GeoN2],
                  espacio: Espacio, w_f: float = 0.5, min_shared_m: float = 1e-6) -> CtxN1:
    ids = sorted(ids)
    n = len(ids)
    sub = {i: geo[i] for i in ids}
    aristas, art = A.construir_adyacencia(sub, min_shared_m)
    pos = {i: k for k, i in enumerate(ids)}
    W = np.zeros((n, n), bool)
    L = np.zeros((n, n))
    for (a, b), lg in aristas.items():
        W[pos[a], pos[b]] = W[pos[b], pos[a]] = True
        L[pos[a], pos[b]] = L[pos[b], pos[a]] = lg
    area = np.array([sub[i].area for i in ids])
    perim = np.array([sub[i].perim for i in ids])
    xy = np.array([[sub[i].proj.centroid.x, sub[i].proj.centroid.y] for i in ids])
    npx = np.array([stats[i].n_px for i in ids], float)
    soc = np.array([stats[i].mu_social for i in ids])
    mu = np.array([np.array(stats[i].sq, float) / stats[i].n_px for i in ids])
    sq_tot = tuple(sum(stats[i].sq[k] for i in ids) for k in range(len(stats[ids[0]].sq)))
    q4_tot = sum(sum(stats[i].q4) for i in ids)
    f_tot = max(A.sse_fisico_bruto(int(npx.sum()), sq_tot, [q4_tot]), 1e-30)
    s_tot = max(A.sse_social_grupo(stats[i] for i in ids), 1e-30)
    f_raw = np.hstack([math.sqrt(w_f / f_tot) * mu, (math.sqrt((1 - w_f) / s_tot) * soc)[:, None]])
    z = np.array([espacio.proyectar(m) for m in mu])
    wm = (npx[:, None] * z).sum(0) / npx.sum()
    ssz = float((npx[:, None] * (z - wm) ** 2).sum()) or 1.0
    sm = (npx * soc).sum() / npx.sum()
    sss = float((npx * (soc - sm) ** 2).sum()) or 1.0
    f_std = np.hstack([math.sqrt(w_f / ssz) * z, (math.sqrt((1 - w_f) / sss) * soc)[:, None]])
    hv = [shapely.get_coordinates(sub[i].proj.convex_hull) for i in ids]
    return CtxN1(n1, ids, n, W, L, art, area, perim, xy, npx, f_raw, f_std, hv)


# --------------------------------------------------------------------------- afinidad y comunidades
def afinidad(ctx: CtxN1) -> np.ndarray:
    f = ctx.f_std
    D = np.sqrt(((f[:, None, :] - f[None]) ** 2).sum(2))
    ed = np.argwhere(np.triu(ctx.W, 1))
    sig = float(np.median([D[i, j] for i, j in ed])) or 1.0
    Lm = float(np.mean([ctx.L[i, j] for i, j in ed if ctx.L[i, j] > 0])) or 1.0
    aff = np.zeros((ctx.n, ctx.n))
    for i, j in ed:
        lg = ctx.L[i, j] if ctx.L[i, j] > 0 else 0.05 * Lm  # arista artificial (isla): peso mínimo
        aff[i, j] = aff[j, i] = math.exp(-D[i, j] ** 2 / (2 * sig ** 2)) * (lg / Lm)
    return aff


def _louvain_propio(aff: np.ndarray, res: float) -> np.ndarray:
    """Louvain determinista (orden de nodos fijo, empates a la comunidad menor) con resolución `res`."""

    mapa = np.arange(len(aff))
    a = aff.copy()
    while True:
        m2 = a.sum()
        if m2 <= 0:
            break
        k = a.sum(1)
        comm = np.arange(len(a))
        tot = k.copy()
        mejoro = False
        movio = True
        while movio:
            movio = False
            for i in range(len(a)):
                ci = int(comm[i])
                tot[ci] -= k[i]
                w: dict[int, float] = {}
                for j in np.nonzero(a[i])[0]:
                    if j != i:
                        w[int(comm[j])] = w.get(int(comm[j]), 0.0) + a[i, j]
                mejor_c, mejor_g = ci, w.get(ci, 0.0) - res * tot[ci] * k[i] / m2
                for c in sorted(w):
                    g = w[c] - res * tot[c] * k[i] / m2
                    if g > mejor_g + 1e-12:
                        mejor_c, mejor_g = c, g
                tot[mejor_c] += k[i]
                if mejor_c != ci:
                    comm[i] = mejor_c
                    movio = mejoro = True
        if not mejoro:
            break
        uniq = sorted(set(comm.tolist()))
        nuevo = np.array([uniq.index(int(c)) for c in comm])
        b = np.zeros((len(uniq), len(uniq)))
        for i in range(len(a)):
            for j in range(len(a)):
                b[nuevo[i], nuevo[j]] += a[i, j]
        mapa = np.array([nuevo[m] for m in mapa])
        if len(uniq) == len(a):
            break
        a = b
    return mapa


def _comunidades(aff: np.ndarray, res: float, motor: str, semilla: int) -> np.ndarray:
    if motor == "leidenalg":
        import igraph as ig
        import leidenalg

        ed = np.argwhere(np.triu(aff > 0, 1))
        g = ig.Graph(n=len(aff), edges=[(int(i), int(j)) for i, j in ed])
        g.es["weight"] = [float(aff[i, j]) for i, j in ed]
        part = leidenalg.find_partition(g, leidenalg.RBConfigurationVertexPartition, weights="weight",
                                        resolution_parameter=res, seed=semilla)
        return np.array(part.membership)
    return _louvain_propio(aff, res)


def particionar_k(aff: np.ndarray, K: int, motor: str, semilla: int) -> np.ndarray:
    """Búsqueda binaria (log10 de la resolución en [-4, 4], 30 pasos) hasta obtener K comunidades;
    si no se alcanza exactamente K, la partición con |k−K| mínimo (primera encontrada)."""

    n = len(aff)
    if K <= 1:
        return np.zeros(n, int)
    if K >= n:
        return np.arange(n)
    lo, hi = -4.0, 4.0
    mejor = None
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        memb = _comunidades(aff, 10 ** mid, motor, semilla)
        k = len(set(memb.tolist()))
        c = abs(k - K)
        if mejor is None or c < mejor[0]:
            mejor = (c, memb)
        if k == K:
            break
        if k < K:
            lo = mid
        else:
            hi = mid
    return mejor[1]


# --------------------------------------------------------------------------- utilidades de partición
def reparar_contiguidad(ctx: CtxN1, labels: np.ndarray) -> tuple[np.ndarray, int]:
    """Red de seguridad (los motores de comunidades dan grupos conexos): los componentes secundarios
    pasan al vecino con más frontera. Devuelve (etiquetas, N2 reasignados)."""

    lab = labels.copy()
    movidos = 0
    while True:
        cambio = False
        for g in sorted(set(lab.tolist())):
            comps = ctx.comps(np.nonzero(lab == g)[0])
            if len(comps) <= 1:
                continue
            keep = max(comps, key=lambda c: (ctx.npx[c].sum(), -c[0]))
            for comp in comps:
                if comp is keep:
                    continue
                cand: dict[int, float] = {}
                for i in comp:
                    for j in np.nonzero(ctx.W[i])[0]:
                        if int(j) not in comp and lab[j] != g:
                            cand[int(lab[j])] = cand.get(int(lab[j]), 0.0) + ctx.L[i, j] + 1e-9
                if cand:
                    lab[comp] = sorted(cand.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                    movidos += len(comp)
            cambio = True
            break
        if not cambio:
            return lab, movidos


def _j_grupo(ctx: CtxN1, idx, n_grupos: int, mu: float, nu: float = 0.0) -> float:
    j = ctx.ss(idx, ctx.f_raw) + (mu * (1 - ctx.pp(idx)) / max(1, n_grupos) if mu else 0.0)
    if nu:
        j += nu * (1 - ctx.solidez(idx)) / max(1, n_grupos)
    return j


def _delta_entrelazo(ctx: CtxN1, lab: np.ndarray, g: int, h: int, i: int, src, dst) -> float:
    """Variación de Σ_{a<b} solape de envolventes al mover el N2 i del grupo g al h (solo cambian los pares con g o h)."""
    resto = [x for x in src if x != i]
    nuevo = dst + [i]
    otros = [np.nonzero(lab == o)[0].tolist() for o in sorted(set(lab.tolist())) if o not in (g, h)]
    antes = ctx.solape_hulls(src, dst) + sum(ctx.solape_hulls(src, o) + ctx.solape_hulls(dst, o) for o in otros)
    despues = ctx.solape_hulls(resto, nuevo) + sum(ctx.solape_hulls(resto, o) + ctx.solape_hulls(nuevo, o) for o in otros)
    return despues - antes


def _vecinos(ctx: CtxN1, lab: np.ndarray, i: int) -> list[int]:
    return sorted({int(lab[j]) for j in np.nonzero(ctx.W[i])[0] if lab[j] != lab[i]})


def aplicar_tope(ctx: CtxN1, lab: np.ndarray, max_n2: int, mu: float, semilla: int, motor: str,
                 nu: float = 0.0, xi: float = 0.0) -> tuple[np.ndarray, dict]:
    """Garantiza todos los grupos ≤ max_n2: primero movimientos a vecinos con cupo, luego división en dos."""

    lab = lab.copy()
    mov = div = 0
    while True:
        tam = {g: int((lab == g).sum()) for g in set(lab.tolist())}
        grandes = sorted(g for g, t in tam.items() if t > max_n2)
        if not grandes:
            return lab, {"movimientos_tope": mov, "divisiones_tope": div}
        g = max(grandes, key=lambda x: (tam[x], -x))
        src = np.nonzero(lab == g)[0].tolist()
        ng = len(tam)
        base_src = _j_grupo(ctx, src, ng, mu, nu)
        mejor = None
        for i in src:
            resto = [x for x in src if x != i]
            if not ctx.conexo(resto):
                continue
            for h in _vecinos(ctx, lab, i):
                if tam[h] + 1 > max_n2:
                    continue
                dst = np.nonzero(lab == h)[0].tolist()
                delta = (_j_grupo(ctx, resto, ng, mu, nu) + _j_grupo(ctx, dst + [i], ng, mu, nu)
                         - base_src - _j_grupo(ctx, dst, ng, mu, nu))
                if xi:
                    delta += xi * _delta_entrelazo(ctx, lab, g, h, i, src, dst)
                k = (delta, i, h)
                if mejor is None or k < mejor:
                    mejor = k
        if mejor is not None:
            lab[mejor[1]] = mejor[2]
            mov += 1
            continue
        # sin movimiento posible: dividir en dos
        sub = afinidad_sub(ctx, src)
        memb = particionar_k(sub, 2, motor, semilla)
        if len(set(memb.tolist())) < 2:
            memb = _biseccion(ctx, src)
        nuevo = int(lab.max()) + 1
        for t, i in enumerate(src):
            if memb[t] == 1:
                lab[i] = nuevo
        lab, _ = reparar_contiguidad(ctx, lab)
        div += 1


def afinidad_sub(ctx: CtxN1, idx: list[int]) -> np.ndarray:
    return afinidad(ctx)[np.ix_(idx, idx)]


def _biseccion(ctx: CtxN1, idx: list[int]) -> np.ndarray:
    pts = ctx.xy[idx]
    eje = int(np.argmax(pts.max(0) - pts.min(0)))
    orden = sorted(range(len(idx)), key=lambda t: (pts[t, eje], idx[t]))
    memb = np.zeros(len(idx), int)
    for t in orden[len(idx) // 2:]:
        memb[t] = 1
    return memb


def refinar(ctx: CtxN1, lab: np.ndarray, mu: float, max_n2: int | None, max_pasadas: int,
            nu: float = 0.0, xi: float = 0.0) -> tuple[np.ndarray, int, int]:
    """Intercambio de N2 de frontera (primera mejora por nodo, mejor destino). Devuelve (lab, pasadas, movimientos)."""

    lab = lab.copy()
    total = 0
    pasadas = 0
    for pasadas in range(1, max_pasadas + 1):
        cambios = 0
        for i in range(ctx.n):
            g = int(lab[i])
            src = np.nonzero(lab == g)[0].tolist()
            if len(src) <= 1:
                continue
            resto = [x for x in src if x != i]
            if not ctx.conexo(resto):
                continue
            ng = len(set(lab.tolist()))
            base_src = _j_grupo(ctx, src, ng, mu, nu)
            mejor = None
            for h in _vecinos(ctx, lab, i):
                dst = np.nonzero(lab == h)[0].tolist()
                if max_n2 is not None and len(dst) + 1 > max_n2:
                    continue
                delta = (_j_grupo(ctx, resto, ng, mu, nu) + _j_grupo(ctx, dst + [i], ng, mu, nu)
                         - base_src - _j_grupo(ctx, dst, ng, mu, nu))
                if xi:
                    delta += xi * _delta_entrelazo(ctx, lab, g, h, i, src, dst)
                if delta < -1e-12 and (mejor is None or (delta, h) < mejor):
                    mejor = (delta, h)
            if mejor:
                lab[i] = mejor[1]
                cambios += 1
        total += cambios
        if not cambios:
            break
    return lab, pasadas, total


def canonico(ctx: CtxN1, lab: np.ndarray) -> list[tuple[str, ...]]:
    gs: dict[int, list[str]] = {}
    for k, g in enumerate(lab):
        gs.setdefault(int(g), []).append(ctx.ids[k])
    return sorted((tuple(sorted(v)) for v in gs.values()), key=lambda t: t[0])


# --------------------------------------------------------------------------- orquestación
@dataclass
class ResultadoFinal:
    params: ParamsFinal
    grupos: dict[str, tuple[str, ...]]
    n1_de: dict[str, str]
    n2_a_nuevo: dict[str, str]
    diagnostico: dict[str, dict] = field(default_factory=dict)
    ctxs: dict[str, CtxN1] = field(default_factory=dict)
    espacio: Espacio | None = None


def calcular_k_base(n1_de_n2: dict[str, str], stats, geoms, params: A.Params, geo_cache=None, n1_ids=None) -> dict[str, int]:
    """K por N1 = número de N1.5 de la línea base (Ward+forma, `agrupar_jerarquia`)."""

    r = A.agrupar_jerarquia(n1_de_n2, stats, geoms, params, n1_ids=n1_ids, geo_cache=geo_cache)
    k: dict[str, int] = {}
    for gid, n1 in r.n1_de.items():
        k[n1] = k.get(n1, 0) + 1
    return k


def agrupar_n15_final(n1_de_n2: dict[str, str], stats: dict[str, A.N2Stats], geoms: dict[str, Any],
                      params: ParamsFinal = ParamsFinal(), n1_ids: Iterable[str] | None = None,
                      geo_cache: dict[str, A.GeoN2] | None = None, k_por_n1: dict[str, int] | None = None,
                      espacio: Espacio | None = None) -> ResultadoFinal:
    """N2 -> N1.5 para cada N1 de ``n1_de_n2``. Determinista (orden por id, semilla fija)."""

    motor = _motor_efectivo(params)
    por_n1: dict[str, list[str]] = {}
    for n2, n1 in n1_de_n2.items():
        por_n1.setdefault(n1, []).append(n2)
    objetivo = sorted(por_n1) if n1_ids is None else sorted(set(n1_ids))
    if geo_cache is None:
        geo_cache = A.preparar_geo(sorted(i for n1 in objetivo for i in por_n1[n1]), geoms)
    if espacio is None:
        espacio = construir_espacio(stats, params.var_pca)
    if k_por_n1 is None:
        k_por_n1 = calcular_k_base(n1_de_n2, stats, geoms, params.k_base, geo_cache, objetivo)
    res = ResultadoFinal(params, {}, {}, {}, {}, {}, espacio)
    for n1 in objetivo:
        ctx = construir_ctx(n1, por_n1[n1], stats, geo_cache, espacio, params.w_fisico)
        K = k_por_n1[n1]
        diag: dict[str, Any] = {"K": K, "motor": motor}
        lab = particionar_k(afinidad(ctx), K, motor, params.semilla)
        diag["K_motor"] = len(set(lab.tolist()))
        lab, rep = reparar_contiguidad(ctx, lab)
        diag["reasignados_contiguidad"] = rep
        mu_tope = params.mu or 0.0
        if params.max_n2 is not None:
            lab, d = aplicar_tope(ctx, lab, params.max_n2, mu_tope, params.semilla, motor, params.nu, params.xi)
            diag.update(d)
        if params.mu is not None:
            lab, pas, mov = refinar(ctx, lab, params.mu, params.max_n2, params.max_pasadas, params.nu, params.xi)
            diag.update({"pasadas_refinamiento": pas, "movimientos_refinamiento": mov})
        res.ctxs[n1] = ctx
        res.diagnostico[n1] = diag
        for k, miembros in enumerate(canonico(ctx, lab), start=1):
            nid = f"{n1}.{ID_PREFIJO_FINAL}{k}"
            res.grupos[nid] = miembros
            res.n1_de[nid] = n1
            for m in miembros:
                res.n2_a_nuevo[m] = nid
    return res


# --------------------------------------------------------------------------- integración con derivacion.py
def agrupar_artifact(artifact, stats: dict[str, A.N2Stats], params: ParamsFinal = ParamsFinal()) -> ResultadoFinal:
    """Agrupación final sobre un `T2Artifact` ya pasado por `derive_geometries` (usa `geom`, no `geom_original`)."""

    n2s = artifact.nodes["n2"]
    n15 = artifact.nodes["n1_5"]
    n1_de = {i: n15[n.padre_id].padre_id for i, n in n2s.items()}
    geoms = {i: n.geom for i, n in n2s.items()}
    return agrupar_n15_final(n1_de, stats, geoms, params)


def leer_mapa_n15(csv_path, artifact) -> dict[str, str]:
    """Lee y VALIDA el CSV versionado ``id_n2, n1, n1_5_final, n1_5_runner`` contra el artefacto (antes de aplicarlo).

    Exige: cabecera exacta; los N2 del CSV son exactamente los del artefacto (sin faltantes, sobrantes ni
    duplicados); ``n1`` coincide con el N1 actual del N2; ``n1_5_runner`` coincide con su padre actual; todo
    N1.5 final pertenece a un solo N1 y su id empieza por ``<n1>.<ID_PREFIJO_FINAL>``. Devuelve N2 -> N1.5 final.
    """

    import csv

    esperado = ["id_n2", "n1", "n1_5_final", "n1_5_runner"]
    with open(csv_path, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        if rd.fieldnames != esperado:
            raise ValueError(f"cabecera del mapeo N1.5 {rd.fieldnames} != {esperado}")
        filas = list(rd)
    n2s, n15 = artifact.nodes["n2"], artifact.nodes["n1_5"]
    ids = [f["id_n2"] for f in filas]
    if len(ids) != len(set(ids)):
        raise ValueError("el mapeo N1.5 repite id_n2")
    faltan, sobran = sorted(set(n2s) - set(ids)), sorted(set(ids) - set(n2s))
    if faltan or sobran:
        raise ValueError(f"mapeo N1.5 vs artefacto: faltan {len(faltan)} N2 {faltan[:3]}, sobran {len(sobran)} {sobran[:3]}")
    n1_de_grupo: dict[str, str] = {}
    mapa: dict[str, str] = {}
    for f in filas:
        n2 = n2s[f["id_n2"]]
        viejo = n15.get(n2.padre_id)
        if viejo is None or f["n1_5_runner"] != n2.padre_id:
            raise ValueError(f"{f['id_n2']}: n1_5_runner {f['n1_5_runner']!r} != padre actual {n2.padre_id!r}")
        if f["n1"] != viejo.padre_id:
            raise ValueError(f"{f['id_n2']}: n1 {f['n1']!r} != N1 del artefacto {viejo.padre_id!r}")
        g = f["n1_5_final"]
        if not g.startswith(f"{f['n1']}.{ID_PREFIJO_FINAL}"):
            raise ValueError(f"{g}: el id no corresponde a {f['n1']}.{ID_PREFIJO_FINAL}<k>")
        if n1_de_grupo.setdefault(g, f["n1"]) != f["n1"]:
            raise ValueError(f"{g} mezcla N1 distintos")
        mapa[f["id_n2"]] = g
    return mapa


def aplicar_agrupacion_n15(artifact, n2_a_n15: dict[str, str]):
    """Reemplaza el nivel N1.5 del runner por el nuevo, tras `derive_geometries`.

    * N2 (regulares y promovidos) conservan id y geometría; su ``padre_id`` pasa al N1.5 nuevo y
      ``propiedades['n1_5_runner_id']`` guarda el N1.5 original (trazabilidad). Un N2 promovido deja de colgar
      de su N1.5 terminal (que desaparece) y se trata como un N2 más.
    * N1.5 nuevo: ``geom`` = unión exacta de las ``geom`` de sus N2 (una llamada a ``unary_union``);
      ``geom_original`` = unión de las ``geom_original`` de sus N2 (el runner no tiene geometría de estos grupos).
    * N1, región y macro no cambian de geometría; se recalculan ``n_hijos`` de los N1 y las propiedades derivadas.
    """

    from .derivacion import SourceNode, _as_multipolygon, _derived_properties

    n2s = artifact.nodes["n2"]
    viejos = artifact.nodes["n1_5"]
    if set(n2_a_n15) != set(n2s):
        raise ValueError("el mapa debe cubrir exactamente los N2 del artefacto")
    miembros: dict[str, list[str]] = {}
    for n2, nid in n2_a_n15.items():
        miembros.setdefault(nid, []).append(n2)
    nuevos: dict[str, Any] = {}
    for nid in sorted(miembros):
        ms = sorted(miembros[nid])
        padres = {viejos[n2s[m].padre_id].padre_id for m in ms}
        if len(padres) != 1:
            raise ValueError(f"{nid} mezcla N1 distintos: {sorted(padres)}")
        geom = _as_multipolygon(unary_union([n2s[m].geom for m in ms]))
        orig = _as_multipolygon(unary_union([n2s[m].geom_original for m in ms]))
        props = {
            "pob": sum(int(n2s[m].propiedades.get("pob", 0)) for m in ms),
            "pob_obs": sum(int(n2s[m].propiedades.get("pob_obs", 0)) for m in ms),
            "n_hojas": sum(int(n2s[m].propiedades.get("n_hojas", 0)) for m in ms),
            "n_ccpp": sum(int(n2s[m].propiedades.get("n_ccpp", 0)) for m in ms),
            "n_ccpp_urbana": 0, "n_ccpp_pequena_ciudad": 0, "n_ccpp_otros": 0,
            "n_hijos": len(ms), "area_km2": None, "polsby_popper": None,
            "prof_origen": 4, "terminal_fuente": False, "nivel_fuente": "agrupacion_n15_final",
            "area_m2_fuente": 0.0, "n_huecos_fuente": 0,
        }
        nuevos[nid] = SourceNode(id=nid, nivel="n1_5", padre_id=padres.pop(), prof_origen=4, geom_original=orig,
                                 raw_wkb=bytes(orig.wkb), propiedades=props, geom=geom)
    for n2, nid in n2_a_n15.items():
        node = n2s[n2]
        node.propiedades["n1_5_runner_id"] = node.padre_id
        node.padre_id = nid
    artifact.nodes["n1_5"] = nuevos
    for nid, node in nuevos.items():
        _derived_properties(node, len(miembros[nid]))
    for n1 in artifact.nodes["n1"].values():
        _derived_properties(n1, sum(1 for x in nuevos.values() if x.padre_id == n1.id))
    return artifact


def validar_jerarquia_final(artifact, tol_m2: float = 1.0) -> dict[str, Any]:
    """Invariantes de la jerarquía final (lanza AssertionError si alguno falla) y cifras medidas."""

    from .derivacion import _planar_area_m2

    n2s, n15, n1s, regs = (artifact.nodes[k] for k in ("n2", "n1_5", "n1", "region"))
    out: dict[str, Any] = {"n2": len(n2s), "n1_5": len(n15), "n1": len(n1s)}
    assert all(n.padre_id in n15 for n in n2s.values()), "N2 con padre inexistente"
    hijos: dict[str, list] = {}
    for n in n2s.values():
        hijos.setdefault(n.padre_id, []).append(n)
    assert set(hijos) == set(n15), "N1.5 sin N2 o N2 huérfanos"
    res15 = ov15 = 0.0
    por_n1: dict[str, list] = {}
    for n in n15.values():
        por_n1.setdefault(n.padre_id, []).append(n)
        assert n.geom.symmetric_difference(unary_union([m.geom for m in hijos[n.id]])).is_empty or \
            _planar_area_m2(n.geom.symmetric_difference(unary_union([m.geom for m in hijos[n.id]]))) <= tol_m2
    resn1 = 0.0
    for n1_id, gs in por_n1.items():
        u = unary_union([g.geom for g in gs])
        resn1 = max(resn1, _planar_area_m2(u.symmetric_difference(n1s[n1_id].geom)))
        for i in range(len(gs)):
            for j in range(i + 1, len(gs)):
                if gs[i].geom.intersects(gs[j].geom):
                    ov15 = max(ov15, _planar_area_m2(gs[i].geom.intersection(gs[j].geom)))
    assert set(por_n1) == set(n1s), "N1 sin N1.5"
    resreg = 0.0
    por_reg: dict[str, list] = {}
    for n in n1s.values():
        por_reg.setdefault(n.padre_id, []).append(n)
    for rid, gs in por_reg.items():
        resreg = max(resreg, _planar_area_m2(unary_union([g.geom for g in gs]).symmetric_difference(regs[rid].geom)))
    out.update({"residual_n1_vs_n15_max_m2": resn1, "solape_n15_max_m2": ov15, "residual_region_vs_n1_max_m2": resreg,
                "n2_por_n15_max": max(len(v) for v in hijos.values()), "n2_por_n15_min": min(len(v) for v in hijos.values())})
    assert resn1 <= tol_m2 and ov15 <= tol_m2 and resreg <= tol_m2, out
    return out
