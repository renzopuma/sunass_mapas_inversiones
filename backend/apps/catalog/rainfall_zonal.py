"""Lluvia por nodo T2 FORMA: asignación geométrica a N2 y agregación jerárquica.

Sin Django ni PostGIS: solo numpy + shapely, para poder probar la regla sin base de datos.

Regla de agregación (única para todas las regiones y niveles)
---------------------------------------------------------------
1. Asignación geométrica en el nivel más fino (N2; cada N2 es la unión exacta de sus hojas,
   así que sumar hojas o medir el N2 da lo mismo). Para cada N2 y cada celda del raster se mide el
   área de la intersección polígono ∩ celda (km², esfera equivalente: ``R² cos(φ) Δλ Δφ`` con φ la
   latitud media del N2). El valor del N2 es la **media ponderada por área** de las celdas con dato:
   ``v = Σ a_c·v_c / Σ a_c``. Las geometrías son las originales, sin simplificar.
2. Cada padre (N1.5, N1, región, macro) es la **media ponderada por área válida de sus hijos**
   publicados: ``v_p = Σ A_i·v_i / Σ A_i`` con ``A_i = área con dato del hijo i``. Equivale a la
   media areal de la unión de los hijos (la geometría del padre es la unión exacta de los hijos).
3. La baseline (media o mediana climatológica de la serie areal diaria del N2, ventana ±N días,
   mismo producto) se calcula en N2 y sube con la misma ponderación (sobre los hijos con valor y
   baseline). ``anomaly``, ``anomaly_pct`` y ``ratio`` se recalculan en cada nivel desde su propio
   valor y baseline. ``percentile`` no es agregable y no se publica en estos niveles.
4. Se publica un nodo solo si su área con dato >= ``min_valid_area_pct`` de su área; un hijo no
   publicado no aporta al padre (así padre = agregación de los hijos publicados, verificable).
5. Áreas y ``n_cells`` son aditivas (``n_cells`` = celdas con dato por nodo; una celda compartida
   por dos hermanos cuenta en cada uno).
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from typing import Sequence

import numpy as np
import shapely

from apps.catalog.rainfall import DEFAULT_LOW_BASELINE_MM, variation_indices

EARTH_RADIUS_KM = 6371.0088
KM2_PER_DEG2 = (math.pi / 180.0) ** 2 * EARTH_RADIUS_KM**2
LEVEL_ORDER = ("n2", "n1_5", "n1", "region", "macro", "nacional")  # de lo más fino a lo más grueso
SAMPLING_MODES = ("areal", "centroid", "max")
MIN_PIECE_FRACTION = 1e-9  # fracción de celda bajo la cual una intersección es ruido numérico


@dataclass
class Overlaps:
    """Pares (nodo, celda) con el área de su intersección en km²."""

    node: np.ndarray  # int64
    cell: np.ndarray  # int64, índice plano fila*ancho+columna
    area_km2: np.ndarray  # float64
    total_km2: np.ndarray  # área completa de cada nodo, también fuera del raster
    n_nodes: int
    centroid_cell: np.ndarray | None = None  # int64 (n_nodes,), celda del punto representativo (-1 si fuera)


def build_overlaps(geoms: Sequence, transform, height: int, width: int) -> Overlaps:
    dx, dy = transform.a, -transform.e
    x0, y0 = transform.c, transform.f
    nodes: list[np.ndarray] = []
    cells: list[np.ndarray] = []
    areas: list[np.ndarray] = []
    total = np.zeros(len(geoms))
    centroid_cell = np.full(len(geoms), -1, dtype=np.int64)
    for g, geom in enumerate(geoms):
        minx, miny, maxx, maxy = geom.bounds
        factor = KM2_PER_DEG2 * math.cos(math.radians((miny + maxy) / 2.0))
        total[g] = geom.area * factor
        if not geom.is_empty:
            pt = geom.representative_point()
            cc_pt = int(math.floor((pt.x - x0) / dx))
            rr_pt = int(math.floor((y0 - pt.y) / dy))
            if 0 <= cc_pt < width and 0 <= rr_pt < height:
                centroid_cell[g] = rr_pt * width + cc_pt
        c0, c1 = max(int(math.floor((minx - x0) / dx)), 0), min(int(math.floor((maxx - x0) / dx)), width - 1)
        r0, r1 = max(int(math.floor((y0 - maxy) / dy)), 0), min(int(math.floor((y0 - miny) / dy)), height - 1)
        if c1 < c0 or r1 < r0:
            continue
        rr, cc = np.meshgrid(np.arange(r0, r1 + 1), np.arange(c0, c1 + 1), indexing="ij")
        rr, cc = rr.ravel(), cc.ravel()
        boxes = shapely.box(x0 + cc * dx, y0 - (rr + 1) * dy, x0 + (cc + 1) * dx, y0 - rr * dy)
        area = shapely.area(shapely.intersection(geom, boxes))
        keep = area > MIN_PIECE_FRACTION * dx * dy
        if not keep.any():
            continue
        nodes.append(np.full(int(keep.sum()), g, dtype=np.int64))
        cells.append((rr[keep] * width + cc[keep]).astype(np.int64))
        areas.append(area[keep] * factor)
    if not nodes:
        empty = np.zeros(0)
        return Overlaps(empty.astype(np.int64), empty.astype(np.int64), empty, total, len(geoms), centroid_cell)
    return Overlaps(np.concatenate(nodes), np.concatenate(cells), np.concatenate(areas), total, len(geoms), centroid_cell)


def zonal_sums(
    ov: Overlaps,
    values: np.ndarray,
    sampling: str = "areal",
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Para uno o varios rasters planos (``(celdas,)`` o ``(celdas, bandas)``; NaN = sin dato).

    ``sampling`` puede ser ``"areal"`` (media ponderada por área), ``"centroid"`` (celda del punto
    representativo del polígono) o ``"max"`` (máximo entre las celdas válidas que intersecan).
    Devuelve (Σ a·v, Σ a con dato, nº de celdas con dato) por nodo, con la misma forma por banda.
    """

    if sampling not in SAMPLING_MODES:
        raise ValueError(f"sampling inválido {sampling!r}; use uno de {SAMPLING_MODES}.")
    vals = values[:, None] if values.ndim == 1 else values
    sampled = vals[ov.cell]  # (pares, bandas)
    ok = np.isfinite(sampled)
    w = ov.area_km2[:, None] * ok
    wv = np.where(ok, sampled, 0.0) * ov.area_km2[:, None]
    num = np.empty((ov.n_nodes, vals.shape[1]))
    den = np.empty_like(num)
    cnt = np.empty_like(num)
    for b in range(vals.shape[1]):
        den[:, b] = np.bincount(ov.node, weights=w[:, b], minlength=ov.n_nodes)
        cnt[:, b] = np.bincount(ov.node, weights=ok[:, b].astype(float), minlength=ov.n_nodes)
        if sampling == "areal":
            num[:, b] = np.bincount(ov.node, weights=wv[:, b], minlength=ov.n_nodes)
        elif sampling == "max":
            vmax = np.full(ov.n_nodes, -np.inf, dtype=np.float64)
            valid_pairs = ok[:, b]
            if valid_pairs.any():
                np.maximum.at(vmax, ov.node[valid_pairs], sampled[valid_pairs, b])
            has_val = den[:, b] > 0
            num[:, b] = np.where(has_val, den[:, b] * np.where(has_val, vmax, 0.0), 0.0)
        else:  # centroid
            if ov.centroid_cell is not None:
                c_idx = ov.centroid_cell
                in_bounds = c_idx >= 0
                c_safe = np.where(in_bounds, c_idx, 0)
                c_vals = vals[c_safe, b]
                c_ok = in_bounds & np.isfinite(c_vals)
                den_eff = np.where(den[:, b] > 0, den[:, b], ov.total_km2)
                den[:, b] = np.where(c_ok, den_eff, 0.0)
                num[:, b] = np.where(c_ok, den_eff * np.where(c_ok, c_vals, 0.0), 0.0)
                cnt[:, b] = np.where(c_ok, np.maximum(cnt[:, b], 1.0), 0.0)
            else:
                # Respaldo si Overlaps se construyó manualmente sin centroid_cell: celda con mayor área.
                best_area = np.full(ov.n_nodes, -1.0, dtype=np.float64)
                best_val = np.zeros(ov.n_nodes, dtype=np.float64)
                for pair_idx in np.flatnonzero(ok[:, b]):
                    g = int(ov.node[pair_idx])
                    a = float(ov.area_km2[pair_idx])
                    if a > best_area[g]:
                        best_area[g] = a
                        best_val[g] = float(sampled[pair_idx, b])
                has_val = (best_area >= 0) & (den[:, b] > 0)
                num[:, b] = np.where(has_val, den[:, b] * best_val, 0.0)
    if values.ndim == 1:
        return num[:, 0], den[:, 0], cnt[:, 0]
    return num, den, cnt


def climatology_baseline(
    ov: Overlaps,
    bands: np.ndarray,
    *,
    min_valid_area_pct: float,
    statistic: str = "median",
    chunk: int = 32,
    sampling: str = "areal",
) -> tuple[np.ndarray, np.ndarray]:
    """Baseline por N2 desde las bandas históricas elegidas (``(celdas, bandas)``).

    Cada banda aporta la media areal (o muestreo ``sampling``) del nodo si cubre >= ``min_valid_area_pct`` del área; los
    ceros cuentan. Devuelve (baseline o NaN, nº de bandas usadas).
    """

    n = ov.n_nodes
    series = np.full((n, bands.shape[1]), np.nan)
    for s in range(0, bands.shape[1], chunk):
        num, den, _ = zonal_sums(ov, bands[:, s:s + chunk], sampling=sampling)
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = num / den
            enough = (den >= ov.total_km2[:, None] * min_valid_area_pct / 100.0 * (1 - 1e-12)) & (den > 0)
        series[:, s:s + chunk] = np.where(enough, mean, np.nan)
    used = np.isfinite(series).sum(axis=1)
    if series.shape[1] == 0:
        return np.full(n, np.nan), used
    reducer = np.nanmedian if statistic == "median" else np.nanmean
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        base = reducer(series, axis=1)
    return np.where(used > 0, base, np.nan), used


@dataclass
class LevelAcc:
    """Acumuladores aditivos de un nivel (índices alineados con ``ids``)."""

    ids: list[str]
    parent: list[str | None]
    area: np.ndarray  # área total km²
    a_val: np.ndarray  # área con dato publicada km² (0 si el nodo no se publica)
    s_val: np.ndarray  # Σ a·v
    a_base: np.ndarray  # área con valor y baseline publicados
    s_base: np.ndarray  # Σ a·baseline
    n_cells: np.ndarray


def gate(acc: LevelAcc, min_valid_area_pct: float) -> tuple[np.ndarray, np.ndarray]:
    """Publica el nodo si su cobertura >= mínimo; lo no publicado se anula para el nivel superior.

    Devuelve (publicado, sin_celdas_con_dato).
    """

    sin_celdas = acc.a_val <= 0
    pub = (acc.a_val > 0) & (acc.a_val >= acc.area * min_valid_area_pct / 100.0 * (1 - 1e-12))
    for arr in (acc.a_val, acc.s_val, acc.a_base, acc.s_base, acc.n_cells):
        arr[~pub] = 0.0
    return pub, sin_celdas


def aggregate_up(child: LevelAcc, parent_ids: list[str], parent_parent: list[str | None]) -> LevelAcc:
    index = {pid: i for i, pid in enumerate(parent_ids)}
    missing = {p for p in child.parent if p not in index}
    if missing:
        raise ValueError(f"padres inexistentes en el nivel superior: {sorted(missing)[:5]}")
    pos = np.array([index[p] for p in child.parent], dtype=np.int64)
    n = len(parent_ids)

    def s(x):
        return np.bincount(pos, weights=x, minlength=n)

    return LevelAcc(parent_ids, parent_parent, s(child.area), s(child.a_val), s(child.s_val),
                    s(child.a_base), s(child.s_base), s(child.n_cells))


def level_acc(
    ov: Overlaps,
    daily: np.ndarray,
    baseline: np.ndarray,
    ids: list[str],
    parents: Sequence[str | None],
    *,
    sampling: str = "areal",
) -> LevelAcc:
    """Construye ``LevelAcc`` midiendo directamente las intersecciones del nivel con el raster."""

    num, den, cnt = zonal_sums(ov, daily, sampling=sampling)
    has_base = np.isfinite(baseline)
    base0 = np.nan_to_num(baseline)
    return LevelAcc(
        list(ids),
        list(parents),
        ov.total_km2.copy(),
        den,
        num,
        np.where(has_base, den, 0.0),
        np.where(has_base, den * base0, 0.0),
        cnt,
    )


def n2_acc(
    ov: Overlaps,
    daily: np.ndarray,
    baseline: np.ndarray,
    ids: list[str],
    parents: Sequence[str | None],
    *,
    sampling: str = "areal",
) -> LevelAcc:
    return level_acc(ov, daily, baseline, ids, parents, sampling=sampling)


def rows_for_level(
    level_code: str,
    acc: LevelAcc,
    pub: np.ndarray,
    sin_celdas: np.ndarray,
    *,
    low_baseline_threshold_mm: float = DEFAULT_LOW_BASELINE_MM,
    mixed_product: bool = False,
) -> list[dict]:
    rows = []
    for i, nid in enumerate(acc.ids):
        area = float(acc.area[i])
        common = {
            "level": level_code, "node_id": nid, "parent_node_id": acc.parent[i], "area_km2": area,
            "valid_area_pct": min(100.0, 100.0 * float(acc.a_val[i]) / area) if (pub[i] and area > 0) else 0.0,
            "n_cells": int(acc.n_cells[i]),
        }
        if not pub[i]:
            reason = "FUERA_DE_COBERTURA" if sin_celdas[i] else "MUESTRA_INSUFICIENTE"
            rows.append({**common, "value_mm": None, "baseline": None, "anomaly": None, "anomaly_pct": None,
                         "ratio": None, "percentile": None, "classification": "sin_dato", "quality": reason,
                         "missing_reason": reason})
            continue
        value = float(acc.s_val[i] / acc.a_val[i])
        base = float(acc.s_base[i] / acc.a_base[i]) if acc.a_base[i] > 0 else None
        idx = variation_indices(value, base, low_baseline_threshold_mm=low_baseline_threshold_mm)
        quality, pct, ratio, cls = idx["quality"], idx["anomaly_pct"], idx["ratio"], idx["classification"]
        if base is not None and quality == "VALID" and acc.a_base[i] < acc.a_val[i] * (1 - 1e-9):
            quality = "BASELINE_PARCIAL"  # la baseline cubre solo parte del área con dato
        if mixed_product:
            pct = ratio = None
            quality, cls = "MIXED_PRODUCT_NO_CALIBRATION", "no_comparable"
        rows.append({**common, "value_mm": value, "baseline": base, "anomaly": idx["anomaly"],
                     "anomaly_pct": pct, "ratio": ratio, "percentile": None, "classification": cls,
                     "quality": quality, "missing_reason": ""})
    return rows


def compute_direct_levels(
    levels: dict[str, tuple[list[str], list[str | None]]],
    overlaps_by_level: dict[str, Overlaps],
    daily: np.ndarray,
    baselines_by_level: dict[str, np.ndarray] | None = None,
    *,
    min_valid_area_pct: float = 50.0,
    low_baseline_threshold_mm: float = DEFAULT_LOW_BASELINE_MM,
    mixed_product: bool = False,
    n2_sampling: str = "areal",
) -> dict[str, list[dict]]:
    """Calcula cada nivel territorial directamente contra su propia geometría (sin ``aggregate_up``)."""

    out: dict[str, list[dict]] = {}
    for nivel in LEVEL_ORDER:
        if nivel not in levels or nivel not in overlaps_by_level:
            continue
        ids, parents = levels[nivel]
        ov = overlaps_by_level[nivel]
        base = baselines_by_level.get(nivel) if baselines_by_level is not None else None
        if base is None:
            base = np.full(ov.n_nodes, np.nan, dtype=np.float64)
        sampling = n2_sampling if nivel == "n2" else "areal"
        acc = level_acc(ov, daily, base, ids, parents, sampling=sampling)
        pub, sin_celdas = gate(acc, min_valid_area_pct)
        out[nivel] = rows_for_level(
            f"t2-{nivel}",
            acc,
            pub,
            sin_celdas,
            low_baseline_threshold_mm=low_baseline_threshold_mm,
            mixed_product=mixed_product,
        )
    return out


def compute_hierarchy(
    levels: dict[str, tuple[list[str], list[str | None]]],
    n2_overlaps: Overlaps | dict[str, Overlaps],
    daily: np.ndarray,
    baseline: np.ndarray | dict[str, np.ndarray],
    *,
    min_valid_area_pct: float = 50.0,
    low_baseline_threshold_mm: float = DEFAULT_LOW_BASELINE_MM,
    mixed_product: bool = False,
    n2_sampling: str = "areal",
) -> dict[str, list[dict]]:
    """Calcula la jerarquía T2.

    Si ``n2_overlaps`` es un ``dict[str, Overlaps]``, calcula cada nivel directamente contra su propia
    geometría (``compute_direct_levels``). Si es un único ``Overlaps`` (N2), mantiene el rollup heredado.
    """

    if isinstance(n2_overlaps, dict):
        baselines = baseline if isinstance(baseline, dict) else {"n2": baseline}
        return compute_direct_levels(
            levels,
            n2_overlaps,
            daily,
            baselines,
            min_valid_area_pct=min_valid_area_pct,
            low_baseline_threshold_mm=low_baseline_threshold_mm,
            mixed_product=mixed_product,
            n2_sampling=n2_sampling,
        )

    acc = n2_acc(n2_overlaps, daily, baseline, *levels["n2"], sampling=n2_sampling)
    out: dict[str, list[dict]] = {}
    present = [nivel for nivel in LEVEL_ORDER if nivel in levels and nivel != "nacional"]
    for k, nivel in enumerate(present):
        if k:
            acc = aggregate_up(acc, *levels[nivel])
        pub, sin_celdas = gate(acc, min_valid_area_pct)
        out[nivel] = rows_for_level(
            f"t2-{nivel}",
            acc,
            pub,
            sin_celdas,
            low_baseline_threshold_mm=low_baseline_threshold_mm,
            mixed_product=mixed_product,
        )
    return out


def verify_rows(rows_by_level: dict[str, list[dict]], *, rel_tol: float = 1e-9) -> list[str]:
    """Valida invariantes por nivel (rangos válidos, no negatividad, nodo PERU en nacional y jerarquía)."""

    problems: list[str] = []
    for nivel, rows in rows_by_level.items():
        if nivel == "nacional" and rows:
            if len(rows) != 1 or rows[0].get("node_id") != "PERU" or rows[0].get("parent_node_id") is not None:
                problems.append("nacional: se esperaba exactamente un nodo 'PERU' con parent_node_id=None")
        for r in rows:
            nid = r.get("node_id")
            if not nid:
                problems.append(f"{nivel}: node_id vacío")
                continue
            area = r.get("area_km2")
            if area is not None and (not math.isfinite(area) or area < 0):
                problems.append(f"{nivel}/{nid}: area_km2 inválida ({area})")
            va = r.get("valid_area_pct")
            if va is not None and (not math.isfinite(va) or va < -rel_tol or va > 100.0 + rel_tol):
                problems.append(f"{nivel}/{nid}: valid_area_pct fuera de [0, 100] ({va})")
            val = r.get("value_mm")
            if val is not None:
                if not math.isfinite(val) or val < 0:
                    problems.append(f"{nivel}/{nid}: value_mm inválido ({val})")
                if va is not None and va <= 0:
                    problems.append(f"{nivel}/{nid}: value_mm publicado con valid_area_pct={va}")
            base = r.get("baseline")
            if base is not None and (not math.isfinite(base) or base < 0):
                problems.append(f"{nivel}/{nid}: baseline inválida ({base})")

    hierarchy_levels = ("n2", "n1_5", "n1", "region", "macro")
    for child_level, parent_level in zip(hierarchy_levels, hierarchy_levels[1:]):
        child_rows = rows_by_level.get(child_level, [])
        parent_rows = rows_by_level.get(parent_level, [])
        if not child_rows or not parent_rows:
            continue
        parent_ids = {r["node_id"] for r in parent_rows}
        for r in child_rows:
            pid = r.get("parent_node_id")
            if pid not in parent_ids:
                problems.append(f"{parent_level}/{pid}: padre sin fila para {child_level}/{r.get('node_id')}")
    return problems


RAINFALL_DAILY_UNIQUE_FIELDS = [
    "level",
    "node_id",
    "observed_date",
    "index_code",
    "product",
    "product_version",
    "aggregation_scope",
    "geometry_version",
]


def load_t2_levels_and_geoms(
    version: str,
) -> tuple[dict[str, tuple[list[str], list[str | None]]], dict[str, list[object]]]:
    """Carga nodos y geometrías FORMA por nivel desde ``t2_nodo``, incluyendo nivel nacional."""
    from django.db import connection

    db_levels = ("n2", "n1_5", "n1", "region", "macro")
    with connection.cursor() as cur:
        cur.execute(
            "SELECT nivel, id, padre_id, ST_AsBinary(geom) FROM t2_nodo WHERE version_id = %s ORDER BY nivel, id",
            [version],
        )
        nodes = cur.fetchall()
    if not nodes:
        raise ValueError(f"No hay nodos en t2_nodo para la versión {version!r}.")
    by_level: dict[str, list[tuple[str, str | None, object]]] = {n: [] for n in db_levels}
    for nivel, nid, padre, wkb in nodes:
        if nivel not in by_level:
            continue
        geom = shapely.from_wkb(bytes(wkb)) if wkb is not None else None
        if geom is None or geom.is_empty or not geom.is_valid:
            raise ValueError(f"Nodo {nivel}/{nid} con geometría vacía o inválida; no se repara en este job.")
        by_level[nivel].append((nid, padre, geom))
    for nivel in db_levels:
        if not by_level[nivel]:
            raise ValueError(f"La versión {version!r} no tiene nodos de nivel {nivel}.")
    for child, parent in zip(db_levels, db_levels[1:]):
        ids = {i for i, _, _ in by_level[parent]}
        bad = [i for i, pad, _ in by_level[child] if pad not in ids]
        if bad:
            raise ValueError(f"{child}: {len(bad)} nodos sin padre {parent} (p. ej. {bad[:3]}).")
    levels: dict[str, tuple[list[str], list[str | None]]] = {
        n: ([i for i, _, _ in rows], [pad for _, pad, _ in rows]) for n, rows in by_level.items()
    }
    geoms_by_level: dict[str, list[object]] = {
        n: [g for _, _, g in rows] for n, rows in by_level.items()
    }
    nacional_geom = shapely.union_all(geoms_by_level["macro"])
    if not nacional_geom.is_valid:
        nacional_geom = shapely.make_valid(nacional_geom)
    if nacional_geom.is_empty or not nacional_geom.is_valid:
        raise ValueError("La geometría nacional disuelta desde macro resultó vacía o inválida.")
    levels["nacional"] = (["PERU"], [None])
    geoms_by_level["nacional"] = [nacional_geom]
    return levels, geoms_by_level


def verify_stored_rainfall(
    version: str,
    observed,
    product: str,
    product_version: str,
    scope: str,
    index_code: str = "rainfall",
) -> list[str]:
    """Relee de la base las filas de una carga y comprueba padre = agregación de hijos."""
    from apps.catalog.models import TerritorialRainfallDaily

    by_level: dict[str, list[dict]] = {n: [] for n in LEVEL_ORDER}
    qs = TerritorialRainfallDaily.objects.filter(
        geometry_version=version,
        observed_date=observed,
        index_code=index_code,
        product=product,
        product_version=product_version,
        aggregation_scope=scope,
    ).values(
        "level", "node_id", "parent_node_id", "area_km2", "valid_area_pct", "value_mm", "baseline", "quality"
    )
    for r in qs.iterator(chunk_size=5000):
        by_level[r["level"].removeprefix("t2-")].append(r)
    return verify_rows(by_level)
