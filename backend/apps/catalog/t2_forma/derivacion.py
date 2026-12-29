"""Carga y derivación estricta de la jerarquía original T2.

Este módulo no abre ni ejecuta miembros del ZIP. Solo lee Parquet/GeoJSON como
datos y mantiene dos geometrías por nodo: ``geom_original`` es la geometría
del runner normalizada a MultiPolygon y ``geom`` se obtiene por particiones
deterministas de arriba hacia abajo. Las particiones usan la geometría fuente
del padre como máscara, asignan cualquier solape al hermano con identificador
lexicográficamente menor y asignan los slivers faltantes al vecino con mayor
frontera compartida (empate por ``id``). No hay reglas por departamento.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from zipfile import ZipFile

import pyarrow.parquet as pq
from pyproj import Transformer
from shapely import get_parts, make_valid, polygonize, set_precision, unary_union
from shapely.geometry import GeometryCollection, MultiPolygon, Point, Polygon, shape
from shapely.wkb import loads as load_wkb


SOURCE_LEVELS = {
    "geo_prof_1.parquet": "macro",
    "geo_prof_2.parquet": "region",
    "geo_prof_3.parquet": "n1",
    "geo_prof_4.parquet": "n1_5",
    "geo_prof_5.parquet": "n2",
}
SOURCE_TO_OFFICIAL = {"macro": "macro", "region": "region", "eje": "n1", "N1": "n1_5", "N2": "n2"}
OFFICIAL_ORDER = ("macro", "region", "n1", "n1_5", "n2")
CCPP_CATEGORIES = ("urbana", "pequeña_ciudad", "otros")
UMBRAL_PEQUENA_CIUDAD = 2_000
UMBRAL_ZONA_URBANA = 15_000

_AREA_CRS = "+proj=aea +lat_1=-5 +lat_2=-42 +lat_0=-21 +lon_0=-60 +datum=WGS84 +units=m +no_defs"
_TO_AREA = Transformer.from_crs("EPSG:4326", _AREA_CRS, always_xy=True)
_PARTITION_GRID = 1e-9

# Single, region-independent hole rule.  Any gap (an uncovered area between
# siblings, or a ring of the national union of region masks) smaller than this
# area is a seam: it is filled and assigned to the neighbour with the longest
# shared frontier (ties: smallest ID).  Any gap at or above it is kept as a
# void.  The set of voids is always derived from the data, never listed here.
UMBRAL_HUECO_M2 = 10_000.0


@dataclass
class SourceNode:
    id: str
    nivel: str
    padre_id: str | None
    prof_origen: int
    geom_original: Any
    raw_wkb: bytes
    propiedades: dict[str, Any]
    es_terminal_promovido: bool = False
    geom: Any | None = None


@dataclass
class T2Artifact:
    zip_path: Path
    zip_sha256: str
    nodes: dict[str, dict[str, SourceNode]]
    hoja_n2: dict[str, str] = field(default_factory=dict)
    diagnostico_particiones: list[dict[str, Any]] = field(default_factory=list)
    huecos_nacionales: list[dict[str, Any]] = field(default_factory=list)

    def all_nodes(self) -> Iterable[SourceNode]:
        for level in OFFICIAL_ORDER:
            yield from self.nodes[level].values()


@dataclass(frozen=True)
class CcppPoint:
    ccpp_id: str
    poblacion: int
    x: float
    y: float


@dataclass(frozen=True)
class CcppAssignment:
    ccpp_id: str
    poblacion: int
    categoria: str
    hoja_id: str | None
    n2_id: str
    n1_5_id: str
    n1_id: str
    metodo: str
    distancia_m: float | None


def _json_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "item"):
        return _json_scalar(value.item())
    return str(value)


def _normalise_multipolygon(geometry: Any) -> Any:
    """Normalize only the collection type; do not simplify or round."""

    if geometry.geom_type == "Polygon":
        return MultiPolygon([geometry])
    if geometry.geom_type == "MultiPolygon":
        return geometry
    valid = make_valid(geometry)
    polygons = [part for part in get_parts(valid) if part.geom_type == "Polygon"]
    if not polygons:
        raise ValueError(f"geometría sin área después de normalizar: {geometry.geom_type}")
    return MultiPolygon(polygons)


def _polygon_parts(geometry: Any) -> list[Any]:
    if geometry is None or geometry.is_empty:
        return []
    fixed = geometry if geometry.is_valid else make_valid(geometry)
    parts: list[Any] = []
    for part in get_parts(fixed):
        if part.geom_type == "Polygon" and not part.is_empty and part.area > 0:
            parts.append(part)
        elif part.geom_type == "MultiPolygon":
            parts.extend(_polygon_parts(part))
        elif part.geom_type == "GeometryCollection":
            parts.extend(_polygon_parts(part))
    return parts


def _as_multipolygon(geometry: Any) -> Any:
    parts = _polygon_parts(geometry)
    if not parts:
        return MultiPolygon([])
    merged = unary_union(parts)
    if merged.geom_type == "Polygon":
        return MultiPolygon([merged])
    if merged.geom_type == "MultiPolygon":
        return merged
    return _as_multipolygon(merged)


def _source_rows(zf: ZipFile, member: str, columns: list[str]) -> list[dict[str, Any]]:
    with zf.open(member) as handle:
        return pq.read_table(handle, columns=columns).to_pylist()


def _source_geometry_rows(zf: ZipFile, member: str) -> list[dict[str, Any]]:
    return _source_rows(zf, member, ["id_nodo", "nivel", "profundidad", "n_hojas", "pob", "area_m2", "perimetro_m", "n_huecos", "wkb"])


def _arbol_rows(zf: ZipFile) -> dict[str, dict[str, Any]]:
    rows = _source_rows(
        zf,
        "arbol.parquet",
        ["id_nodo", "padre", "nivel", "profundidad", "n_hijos", "terminal", "n_hojas", "n_ccpp", "pob", "pob_obs"],
    )
    return {str(row["id_nodo"]): row for row in rows}


def _node_properties(geometry_row: dict[str, Any], tree_row: dict[str, Any], source_level: str) -> dict[str, Any]:
    return {
        "pob": int(tree_row.get("pob") or geometry_row.get("pob") or 0),
        "pob_obs": int(tree_row.get("pob_obs") or 0),
        "n_hojas": int(tree_row.get("n_hojas") or geometry_row.get("n_hojas") or 0),
        "n_ccpp": int(tree_row.get("n_ccpp") or 0),
        "n_ccpp_urbana": 0,
        "n_ccpp_pequena_ciudad": 0,
        "n_ccpp_otros": 0,
        "n_hijos": int(tree_row.get("n_hijos") or 0),
        "area_km2": None,
        "polsby_popper": None,
        "prof_origen": int(geometry_row.get("profundidad") or tree_row.get("profundidad") or 0),
        "terminal_fuente": bool(tree_row.get("terminal")),
        "nivel_fuente": str(tree_row.get("nivel") or source_level),
        "area_m2_fuente": float(geometry_row.get("area_m2") or 0),
        "n_huecos_fuente": int(geometry_row.get("n_huecos") or 0),
    }


def _load_hoja_n2(zf: ZipFile) -> dict[str, str]:
    rows = _source_rows(zf, "hoja_nodo.parquet", ["id_hoja", "profundidad", "nivel", "id_nodo"])
    return {
        str(row["id_hoja"]): str(row["id_nodo"])
        for row in rows
        if int(row["profundidad"]) == 5 and str(row["nivel"]) == "N2"
    }


def read_artifact(zip_path: str | Path) -> T2Artifact:
    """Read the source hierarchy and retain every source WKB unchanged in memory."""

    path = Path(zip_path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with ZipFile(path) as zf:
        names = set(zf.namelist())
        required = set(SOURCE_LEVELS) | {"arbol.parquet", "hoja_nodo.parquet"}
        missing = sorted(required - names)
        if missing:
            raise ValueError(f"faltan miembros T2 requeridos: {missing}")
        tree = _arbol_rows(zf)
        nodes: dict[str, dict[str, SourceNode]] = {level: {} for level in OFFICIAL_ORDER}
        for member, official_level in SOURCE_LEVELS.items():
            for row in _source_geometry_rows(zf, member):
                node_id = str(row["id_nodo"])
                tree_row = tree.get(node_id)
                if tree_row is None:
                    raise ValueError(f"{member}: nodo ausente en arbol.parquet: {node_id}")
                raw_wkb = bytes(row["wkb"])
                original = _normalise_multipolygon(load_wkb(raw_wkb))
                parent = tree_row.get("padre")
                nodes[official_level][node_id] = SourceNode(
                    id=node_id,
                    nivel=official_level,
                    padre_id=str(parent) if parent not in (None, "") else None,
                    prof_origen=int(row["profundidad"]),
                    geom_original=original,
                    raw_wkb=raw_wkb,
                    propiedades=_node_properties(row, tree_row, official_level),
                )

        expected_source_ids = {
            "macro": {node_id for node_id, row in tree.items() if int(row["profundidad"]) == 1},
            "region": {node_id for node_id, row in tree.items() if int(row["profundidad"]) == 2},
            "n1": {node_id for node_id, row in tree.items() if int(row["profundidad"]) == 3},
            "n1_5": {node_id for node_id, row in tree.items() if int(row["profundidad"]) == 4},
            "n2": {node_id for node_id, row in tree.items() if int(row["profundidad"]) == 5},
        }
        for level in ("macro", "region", "n1", "n1_5"):
            if set(nodes[level]) != expected_source_ids[level]:
                raise ValueError(f"IDs fuente no coinciden en {level}")
        if set(nodes["n2"]) != expected_source_ids["n2"]:
            raise ValueError("IDs fuente no coinciden en n2 regular")

        terminals = [
            node
            for node in nodes["n1_5"].values()
            if bool(tree[node.id].get("terminal")) and int(tree[node.id].get("n_hijos") or 0) == 0
        ]
        regular_n2 = nodes["n2"]
        for terminal in terminals:
            promoted_id = f"{terminal.id}.1"
            if promoted_id in regular_n2:
                raise ValueError(f"colisión del N2 terminal promovido: {promoted_id}")
            props = dict(terminal.propiedades)
            props.update(
                {
                    "n_hijos": 0,
                    "nivel_fuente": "N1",
                    "terminal_fuente": True,
                    "promovido_desde": terminal.id,
                    "n2_terminal_id": promoted_id,
                }
            )
            regular_n2[promoted_id] = SourceNode(
                id=promoted_id,
                nivel="n2",
                padre_id=terminal.id,
                prof_origen=4,
                geom_original=terminal.geom_original,
                raw_wkb=terminal.raw_wkb,
                propiedades=props,
                es_terminal_promovido=True,
            )

        artifact = T2Artifact(path, digest, nodes, _load_hoja_n2(zf))
    validate_source_counts(artifact)
    return artifact


def validate_source_counts(artifact: T2Artifact) -> None:
    expected = {"macro": 5, "region": 26, "n1": 130, "n1_5": 650, "n2": 2_434}
    actual = {level: len(artifact.nodes[level]) for level in OFFICIAL_ORDER}
    if actual != expected:
        raise ValueError(f"conteos fuente incompatibles: esperados={expected}, actuales={actual}")
    for level in OFFICIAL_ORDER[1:]:
        parent_level = OFFICIAL_ORDER[OFFICIAL_ORDER.index(level) - 1]
        for node in artifact.nodes[level].values():
            if node.padre_id not in artifact.nodes[parent_level]:
                raise ValueError(f"padre {node.padre_id!r} no existe para {level}:{node.id}")
    promoted = [node for node in artifact.nodes["n2"].values() if node.es_terminal_promovido]
    if len(promoted) != 204 or any(node.padre_id not in artifact.nodes["n1_5"] for node in promoted):
        raise ValueError("los N2 terminales promovidos no cumplen 204/padre N1.5")


def _winner(face: Any, candidates: dict[str, Any]) -> str:
    """Choose the candidate with the longest frontier shared with ``face``.

    The final tie-break is the lexicographically smallest node ID, so the
    result is independent of input order and territorial labels.
    """

    scores = {
        node_id: float(face.boundary.intersection(candidate.boundary).length)
        for node_id, candidate in candidates.items()
        if not candidate.is_empty
    }
    if not scores:
        raise ValueError("cara sin candidatos geométricos")
    max_shared = max(scores.values())
    if max_shared == 0.0:
        # Only touching at points (or not at all): nearest candidate wins.
        distances = {node_id: float(face.distance(candidates[node_id])) for node_id in scores}
        nearest = min(distances.values())
        return min(node_id for node_id, dist in distances.items() if dist == nearest)
    return min(node_id for node_id, shared in scores.items() if shared == max_shared)


def _union_faces(faces: list[Any]) -> Any:
    """Union polygon faces without a second normalization/union pass."""

    if not faces:
        return MultiPolygon([])
    merged = unary_union(faces)
    if merged.geom_type == "Polygon":
        return MultiPolygon([merged])
    if merged.geom_type == "MultiPolygon":
        return merged
    return _as_multipolygon(merged)


def partition_children(
    parent_target: Any,
    child_sources: dict[str, Any],
    *,
    min_void_m2: float = UMBRAL_HUECO_M2,
) -> dict[str, Any]:
    """Partition a parent with one planar-face construction.

    Precision is applied exactly once to the input mask and child geometries.
    Boundary linework is polygonized into faces. Each face is assigned to the
    child that covers it and has the largest shared frontier; ties use the
    smallest child ID. A face with no covering child is sent to the same
    frontier winner when its connected gap is smaller than ``min_void_m2``;
    larger gaps stay as voids. The rule is the same for every region.
    Results are never precision-snapped or repaired in a second pass.
    """

    # This is the only precision operation in a regional partition.  Do not
    # call set_precision on a result or on a parent derived from its children.
    target = _normalise_multipolygon(set_precision(parent_target, _PARTITION_GRID))
    if target.is_empty:
        raise ValueError("padre vacío durante la derivación")
    candidates = {
        node_id: _normalise_multipolygon(set_precision(source, _PARTITION_GRID))
        for node_id, source in sorted(child_sources.items())
    }
    if not candidates:
        raise ValueError("padre sin hijos durante la derivación")

    linework = unary_union(
        [target.boundary, *(candidate.boundary for candidate in candidates.values())]
    )
    faces = sorted(
        (
            face
            for face in get_parts(polygonize(get_parts(linework)))
            if target.covers(face.representative_point())
        ),
        key=lambda face: face.wkb,
    )
    if not faces:
        raise ValueError("la máscara no produjo caras planares")

    assigned_faces: dict[str, list[Any]] = {node_id: [] for node_id in sorted(candidates)}
    uncovered: list[Any] = []
    for face in faces:
        representative = face.representative_point()
        covering = {
            node_id: candidate
            for node_id, candidate in candidates.items()
            if candidate.covers(representative)
        }
        if covering:
            assigned_faces[_winner(face, covering)].append(face)
        else:
            uncovered.append(face)

    # Gaps are connected components of the uncovered faces, so the threshold
    # applies to the whole gap and not to each polygonization fragment.
    voids: list[Any] = []
    if uncovered:
        for gap in get_parts(unary_union(uncovered)):
            if gap.geom_type != "Polygon" or gap.is_empty:
                continue
            if _planar_area_m2(gap) < min_void_m2:
                assigned_faces[_winner(gap, candidates)].append(gap)
            else:
                voids.append(gap)

    result = {node_id: _union_faces(face_list) for node_id, face_list in assigned_faces.items()}
    empty = [node_id for node_id, geometry in result.items() if geometry.is_empty]
    if empty:
        raise ValueError(f"partición dejó hijos vacíos: {empty[:5]}")
    union_result = _as_multipolygon(unary_union(list(result.values())))
    residual_geometry = union_result.symmetric_difference(target)
    if voids:
        residual_geometry = residual_geometry.difference(_as_multipolygon(unary_union(voids)))
    residual = _planar_area_m2(residual_geometry)
    # The caller derives the published parent from the returned child union.
    # Keep the measured source-mask residual for the audit; do not add a
    # repair loop or precision snap when it exceeds 1 m².
    partition_children.last_residual_m2 = residual
    partition_children.last_face_count = len(faces)
    partition_children.last_voids = [
        {"area_m2": _planar_area_m2(void), "punto": void.representative_point().wkt}
        for void in voids
    ]
    return result


def _project_area(geometry: Any) -> Any:
    from shapely.ops import transform

    return transform(_TO_AREA.transform, geometry)


_METERS_PER_DEGREE = 111_319.49079327357


def _planar_area_m2(geometry: Any) -> float:
    """Area in m2 of a *difference* geometry computed in the 4326 plane.

    Residuals (symmetric differences) must be measured where they were
    computed: the planar EPSG:4326 plane in which both geometries share
    their linework. Projecting a sliver to Albers re-curves each segment
    through its own vertices, so a collinear vertex inserted by noding turns
    a 1e-16 deg2 sliver into ~100 m2 of artefact. The planar area in deg2
    is scaled by cos(latitude) of each part; that scale is smooth, so it is
    exact to well below the 1 m2 tolerance for sliver-size parts.
    """

    import math

    total = 0.0
    for part in get_parts(geometry):
        if part.is_empty or part.area == 0.0:
            continue
        total += part.area * math.cos(math.radians(part.centroid.y)) * _METERS_PER_DEGREE**2
    return total


def _derived_properties(node: SourceNode, children_count: int | None) -> None:
    projected = _project_area(node.geom)
    area = float(projected.area)
    perimeter = float(projected.length)
    if children_count is not None:
        node.propiedades["n_hijos"] = children_count
    node.propiedades["area_km2"] = area / 1_000_000.0
    node.propiedades["polsby_popper"] = (4.0 * math.pi * area / (perimeter * perimeter)) if perimeter else None


def close_national_seams(
    artifact: T2Artifact, *, min_void_m2: float = UMBRAL_HUECO_M2, max_passes: int = 6
) -> list[dict[str, Any]]:
    """Repeat the seam closing until the national union has no ring below the threshold.

    Re-noding the union of a neighbour with a filled ring can leave a
    floating-point hairline; the next pass closes it with the same rule.
    """

    for _ in range(max_passes):
        voids, filled = _close_national_seams_once(artifact, min_void_m2=min_void_m2)
        if not filled:
            return voids
    raise ValueError("el cierre de costuras nacionales no converge")


def _close_national_seams_once(artifact: T2Artifact, *, min_void_m2: float) -> tuple[list[dict[str, Any]], int]:
    """Apply the single hole rule to the national union of the regions.

    Every ring of that union smaller than ``min_void_m2`` is a seam (a source
    gap or a snapping hairline between neighbouring regions). It is assigned
    to the region with the longest shared frontier, then, inside that region,
    to the N2 with the longest shared frontier; ancestors are re-derived as the
    union of their children. Rings at or above the threshold are kept and
    returned as the voids of the version. Nothing here depends on an ID.
    """

    regions = {node.id: node for node in artifact.nodes["region"].values()}
    national = unary_union([node.geom for node in regions.values()])
    n2_by_region: dict[str, dict[str, Any]] = {}
    for n2 in artifact.nodes["n2"].values():
        n2_by_region.setdefault(_region_of(artifact, n2), {})[n2.id] = n2.geom
    voids: list[dict[str, Any]] = []
    touched_n2: dict[str, list[Any]] = {}
    for polygon in _polygon_parts(national):
        for ring in polygon.interiors:
            # A ring may contain islands (other polygons of the union); the
            # gap is the ring interior without them.
            for hole in _polygon_parts(Polygon(ring).difference(national)):
                area = _planar_area_m2(hole)
                if area >= min_void_m2:
                    voids.append({"area_m2": area, "punto": hole.representative_point().wkt})
                    continue
                region_id = _winner(hole, {rid: node.geom for rid, node in regions.items()})
                touched_n2.setdefault(_winner(hole, n2_by_region[region_id]), []).append(hole)
    for n2_id, holes in touched_n2.items():
        n2 = artifact.nodes["n2"][n2_id]
        n2.geom = _as_multipolygon(unary_union([n2.geom, *holes]))
    affected = {
        level: {_ancestor(artifact, artifact.nodes["n2"][n2_id], level) for n2_id in touched_n2}
        for level in ("n1_5", "n1", "region")
    }
    for level in ("n1_5", "n1", "region"):
        child_level = _child_level(level)
        for node_id in sorted(affected[level]):
            kids = [c.geom for c in artifact.nodes[child_level].values() if c.padre_id == node_id]
            artifact.nodes[level][node_id].geom = _as_multipolygon(unary_union(kids))
    voids.sort(key=lambda void: -void["area_m2"])
    return voids, sum(len(holes) for holes in touched_n2.values())


def _ancestor(artifact: T2Artifact, node: SourceNode, level: str) -> str:
    current = node
    while current.nivel != level:
        current = artifact.nodes[_parent_level(current.nivel)][current.padre_id]
    return current.id


def _parent_level(level: str) -> str:
    return OFFICIAL_ORDER[OFFICIAL_ORDER.index(level) - 1]


def _region_of(artifact: T2Artifact, node: SourceNode) -> str:
    return _ancestor(artifact, node, "region")


def derive_geometries(artifact: T2Artifact) -> T2Artifact:
    """Derive the hierarchy by one planar partition per source region.

    The source region is the only mask. Its base is the union of all regular
    N2 and promoted terminal N2 descendants. Faces are assigned once, then
    every published ancestor is a union of its already-derived children. This
    avoids a country/macro partition and makes the parent-child invariant a
    construction rule without an iterative repair pass.
    """

    def children(level: str, parent_id: str) -> dict[str, SourceNode]:
        return {
            node.id: node
            for node in artifact.nodes[level].values()
            if node.padre_id == parent_id
        }

    def union_children(child_nodes: Iterable[SourceNode]) -> Any:
        geometries = [node.geom for node in child_nodes if node.geom is not None]
        if not geometries:
            raise ValueError("padre sin geometrías hijas derivadas")
        return _as_multipolygon(unary_union(geometries))

    n1_by_region = {
        region.id: sorted(children("n1", region.id).values(), key=lambda node: node.id)
        for region in artifact.nodes["region"].values()
    }
    n15_by_n1 = {
        n1.id: sorted(children("n1_5", n1.id).values(), key=lambda node: node.id)
        for n1 in artifact.nodes["n1"].values()
    }
    n2_by_n15 = {
        n15.id: sorted(children("n2", n15.id).values(), key=lambda node: node.id)
        for n15 in artifact.nodes["n1_5"].values()
    }

    for region in sorted(artifact.nodes["region"].values(), key=lambda node: node.id):
        started = time.perf_counter()
        n1_children = n1_by_region[region.id]
        n15_children = [n15 for n1 in n1_children for n15 in n15_by_n1[n1.id]]
        base_n2 = [n2 for n15 in n15_children for n2 in n2_by_n15[n15.id]]
        if not base_n2:
            raise ValueError(f"región sin base N2: {region.id}")

        regional_n2 = partition_children(
            region.geom_original,
            {node.id: node.geom_original for node in base_n2},
        )
        for node in base_n2:
            node.geom = regional_n2[node.id]
        for n15 in n15_children:
            n15.geom = union_children(n2_by_n15[n15.id])
        for n1 in n1_children:
            n1.geom = union_children(n15_by_n1[n1.id])
        region.geom = union_children(n1_children)

        regional_residual = _planar_area_m2(
            region.geom.symmetric_difference(region.geom_original)
        )
        region_iou_nodes = n1_children + n15_children + base_n2
        ious = []
        for node in region_iou_nodes:
            union_area = _project_area(node.geom_original.union(node.geom)).area
            ious.append(float(_project_area(node.geom_original.intersection(node.geom)).area / union_area) if union_area else 1.0)
        artifact.diagnostico_particiones.append(
            {
                "region_id": region.id,
                "tiempo_s": time.perf_counter() - started,
                "residual_m2_vs_region": float(regional_residual),
                "residual_m2_vs_mascara": float(getattr(partition_children, "last_residual_m2", 0.0)),
                "iou_min": min(ious, default=1.0),
                "n_caras": int(getattr(partition_children, "last_face_count", 0)),
                "n_base_n2": len(base_n2),
                "huecos": list(getattr(partition_children, "last_voids", [])),
            }
        )

    artifact.huecos_nacionales = close_national_seams(artifact)

    for macro in sorted(artifact.nodes["macro"].values(), key=lambda node: node.id):
        macro_children = sorted(children("region", macro.id).values(), key=lambda node: node.id)
        macro.geom = union_children(macro_children)

    for level in OFFICIAL_ORDER:
        for node in artifact.nodes[level].values():
            if node.geom is None:
                raise ValueError(f"nodo sin geometría derivada: {level}:{node.id}")
            child_level = _child_level(level)
            child_count = None if child_level is None else sum(
                child.padre_id == node.id for child in artifact.nodes[child_level].values()
            )
            _derived_properties(node, child_count)
    return artifact


def _child_level(level: str) -> str | None:
    index = OFFICIAL_ORDER.index(level)
    return OFFICIAL_ORDER[index + 1] if index + 1 < len(OFFICIAL_ORDER) else None


def classify_population(population: Any) -> str:
    try:
        value = int(population) if population is not None else 0
    except (TypeError, ValueError):
        value = 0
    if value >= UMBRAL_ZONA_URBANA:
        return "urbana"
    if value >= UMBRAL_PEQUENA_CIUDAD:
        return "pequeña_ciudad"
    return "otros"


def _property(properties: dict[str, Any], *names: str) -> Any:
    lower = {str(key).lower(): value for key, value in properties.items()}
    for name in names:
        value = lower.get(name.lower())
        if value not in (None, ""):
            return value
    return None


def read_ccpp_zip(zip_path: str | Path) -> list[CcppPoint]:
    path = Path(zip_path)
    with ZipFile(path) as zf:
        members = [name for name in zf.namelist() if name.endswith("insumos/ccpp_arcgis_completo.geojson")]
        if not members:
            raise ValueError("el ZIP CCPP no contiene insumos/ccpp_arcgis_completo.geojson")
        with zf.open(members[0]) as handle:
            payload = json.load(handle)
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        raise ValueError("el GeoJSON CCPP no es un FeatureCollection")
    out: list[CcppPoint] = []
    seen: set[str] = set()
    for index, feature in enumerate(features):
        properties = feature.get("properties") or {}
        ccpp_id = _property(properties, "id_ccpp", "ccpp_id", "codigo_ccpp", "cod_ccpp", "ubigeo_ccpp")
        if ccpp_id is None:
            ccpp_id = feature.get("id")
        if ccpp_id in (None, ""):
            raise ValueError(f"CCPP sin identificador en feature {index}")
        ccpp_id = str(ccpp_id)
        if ccpp_id in seen:
            raise ValueError(f"CCPP duplicado: {ccpp_id}")
        seen.add(ccpp_id)
        population = _property(properties, "poblacion", "pob", "population", "pob_obs")
        try:
            population_int = int(population or 0)
        except (TypeError, ValueError):
            population_int = 0
        geometry = shape(feature.get("geometry"))
        if not isinstance(geometry, Point):
            raise ValueError(f"CCPP {ccpp_id} no es un punto")
        out.append(CcppPoint(ccpp_id, population_int, float(geometry.x), float(geometry.y)))
    return out


def assignments_from_postgis(connection: Any, version_id: str, points: list[CcppPoint], hoja_n2: dict[str, str]) -> list[CcppAssignment]:
    """Use ST_Covers for containment and a metric nearest-N2 fallback."""

    if not points:
        return []
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TEMP TABLE t2_ccpp_input (
                ccpp_id varchar(160) PRIMARY KEY,
                poblacion bigint NOT NULL,
                geom geometry(Point, 4326) NOT NULL
            ) ON COMMIT DROP
            """
        )
        cursor.executemany(
            "INSERT INTO t2_ccpp_input (ccpp_id, poblacion, geom) VALUES (%s, %s, ST_SetSRID(ST_Point(%s, %s), 4326))",
            [(point.ccpp_id, point.poblacion, point.x, point.y) for point in points],
        )
        cursor.execute(
            """
            SELECT c.ccpp_id, c.poblacion, n.id, n.padre_id, p.padre_id
            FROM t2_ccpp_input c
            JOIN t2_nodo n
              ON n.version_id = %s AND n.nivel = 'n2' AND ST_Covers(n.geom, c.geom)
            JOIN t2_nodo p
              ON p.version_id = n.version_id AND p.nivel = 'n1_5' AND p.id = n.padre_id
            ORDER BY c.ccpp_id, n.id
            """,
            [version_id],
        )
        contained_rows = cursor.fetchall()
        by_id: dict[str, list[tuple[Any, ...]]] = {}
        for row in contained_rows:
            by_id.setdefault(str(row[0]), []).append(row)
        ambiguous = sorted(ccpp_id for ccpp_id, rows in by_id.items() if len(rows) != 1)
        if ambiguous:
            raise ValueError(f"CCPP ambiguos por ST_Covers: {ambiguous[:10]}")

        points_by_id = {point.ccpp_id: point for point in points}
        assignments: list[CcppAssignment] = []
        for point in points:
            rows = by_id.get(point.ccpp_id)
            if rows:
                _, population, n2_id, n15_id, n1_id = rows[0]
                assignments.append(
                    CcppAssignment(
                        point.ccpp_id,
                        int(population),
                        classify_population(population),
                        point.ccpp_id if point.ccpp_id in hoja_n2 else None,
                        str(n2_id),
                        str(n15_id),
                        str(n1_id),
                        "contiene",
                        None,
                    )
                )
                continue
            cursor.execute(
                """
                SELECT n.id, n.padre_id, p.padre_id,
                       ST_Distance(c.geom::geography, n.geom::geography)
                FROM t2_ccpp_input c
                JOIN t2_nodo n
                  ON n.version_id = %s AND n.nivel = 'n2'
                JOIN t2_nodo p
                  ON p.version_id = n.version_id AND p.nivel = 'n1_5' AND p.id = n.padre_id
                WHERE c.ccpp_id = %s
                ORDER BY ST_Distance(c.geom::geography, n.geom::geography), n.id
                LIMIT 1
                """,
                [version_id, point.ccpp_id],
            )
            nearest = cursor.fetchone()
            if nearest is None:
                raise ValueError(f"no existe N2 para fallback de {point.ccpp_id}")
            n2_id, n15_id, n1_id, distance_m = nearest
            assignments.append(
                CcppAssignment(
                    point.ccpp_id,
                    point.poblacion,
                    classify_population(point.poblacion),
                    point.ccpp_id if point.ccpp_id in hoja_n2 else None,
                    str(n2_id),
                    str(n15_id),
                    str(n1_id),
                    "vecindad",
                    float(distance_m),
                )
            )
        return assignments


def aggregate_properties(artifact: T2Artifact, assignments: Iterable[CcppAssignment]) -> None:
    """Aggregate CCPP counts and observed population along the parent chain."""

    by_key = {(node.nivel, node.id): node for node in artifact.all_nodes()}
    children_by_level = {level: OFFICIAL_ORDER[index + 1] if index + 1 < len(OFFICIAL_ORDER) else None for index, level in enumerate(OFFICIAL_ORDER)}
    for node in artifact.all_nodes():
        for key in ("n_ccpp", "n_ccpp_urbana", "n_ccpp_pequena_ciudad", "n_ccpp_otros"):
            node.propiedades[key] = 0
        node.propiedades["pob"] = 0
    for assignment in assignments:
        level = "n2"
        node_id = assignment.n2_id
        while node_id:
            node = by_key[(level, node_id)]
            node.propiedades["pob"] += assignment.poblacion
            node.propiedades["n_ccpp"] += 1
            # la categoría se llama "pequeña_ciudad" pero la propiedad es ASCII: n_ccpp_pequena_ciudad
            node.propiedades["n_ccpp_" + assignment.categoria.replace("ñ", "n")] += 1
            if level == "macro":
                break
            parent_level = OFFICIAL_ORDER[OFFICIAL_ORDER.index(level) - 1]
            node_id = node.padre_id or ""
            level = parent_level


def artifact_summary(artifact: T2Artifact) -> dict[str, Any]:
    return {
        "zip_sha256": artifact.zip_sha256,
        "counts": {level: len(artifact.nodes[level]) for level in OFFICIAL_ORDER},
        "terminal_promoted": sum(node.es_terminal_promovido for node in artifact.nodes["n2"].values()),
        "terminal_ids_example": sorted(node.id for node in artifact.nodes["n2"].values() if node.es_terminal_promovido)[:5],
        "hoja_n2_rows": len(artifact.hoja_n2),
        "partition_calls": len(artifact.diagnostico_particiones),
        "partition_max_residual_m2": max(
            (row["residual_m2_vs_mascara"] for row in artifact.diagnostico_particiones),
            default=0.0,
        ),
    }
