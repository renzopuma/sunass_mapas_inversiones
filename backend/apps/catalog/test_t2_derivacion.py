"""Unit tests for the A3 regional planar partition."""

from __future__ import annotations

from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, box
from shapely.ops import unary_union

from apps.catalog.t2_forma.derivacion import (
    SourceNode,
    T2Artifact,
    derive_geometries,
    partition_children,
)


def _multi(geometry):
    return geometry if geometry.geom_type == "MultiPolygon" else MultiPolygon([geometry])


def _node(node_id, level, parent, geometry, depth):
    source = _multi(geometry)
    return SourceNode(
        id=node_id,
        nivel=level,
        padre_id=parent,
        prof_origen=depth,
        geom_original=source,
        raw_wkb=bytes(source.wkb),
        propiedades={"n_hijos": 0, "n_hojas": 0, "n_ccpp": 0, "pob": 0},
    )


def test_partition_assigns_gap_once_and_is_deterministic():
    mask = _multi(box(0, 0, 4, 4))
    sources = {
        "B": _multi(box(2.5, 0, 4, 4)),
        "A": _multi(box(0, 0, 1.5, 4)),
    }

    first = partition_children(mask, sources, min_void_m2=1e18)
    second = partition_children(mask, sources, min_void_m2=1e18)

    expected = mask
    assert unary_union(list(first.values())).equals(expected)
    assert first["A"].equals(second["A"])
    assert first["B"].equals(second["B"])
    assert first["A"].covers(box(1.5, 0, 2.5, 4).representative_point())
    assert partition_children.last_face_count >= 3


def test_derive_uses_one_regional_partition_and_unions_ancestors():
    region_geometry = _multi(box(0, 0, 4, 4))
    nodes = {
        "macro": {"M": _node("M", "macro", None, region_geometry, 1)},
        "region": {"R": _node("R", "region", "M", region_geometry, 2)},
        "n1": {"R_1": _node("R_1", "n1", "R", region_geometry, 3)},
        "n1_5": {"R_1.1": _node("R_1.1", "n1_5", "R_1", region_geometry, 4)},
        "n2": {
            "R_1.1.1": _node("R_1.1.1", "n2", "R_1.1", box(0, 0, 2, 4), 5),
            "R_1.1.2": _node("R_1.1.2", "n2", "R_1.1", box(2, 0, 4, 4), 5),
        },
    }
    artifact = T2Artifact(Path("fixture.zip"), "fixture", nodes)

    derive_geometries(artifact)

    for level in ("macro", "region", "n1", "n1_5"):
        assert nodes[level][next(iter(nodes[level]))].geom.equals(region_geometry)
    assert len(artifact.diagnostico_particiones) == 1
    assert artifact.diagnostico_particiones[0]["region_id"] == "R"
    assert artifact.diagnostico_particiones[0]["n_base_n2"] == 2


def test_planar_residual_ignores_projection_artefact_of_collinear_vertex():
    from shapely.geometry import Polygon

    from apps.catalog.t2_forma.derivacion import _planar_area_m2

    sliver = Polygon([(-70.0, -18.0), (-69.5, -18.0), (-69.0, -18.0 + 1e-15), (-70.0, -18.0)])
    assert _planar_area_m2(sliver) < 1.0


def test_hole_rule_is_one_area_threshold_without_ids():
    # Two siblings leave a gap in the middle: below the threshold it is a seam
    # (assigned to the longest-frontier neighbour), at or above it is a void.
    mask = _multi(box(0, 0, 4, 4))
    sources = {"A": _multi(box(0, 0, 1.5, 4)), "B": _multi(box(2.5, 0, 4, 4))}

    seam = partition_children(mask, sources, min_void_m2=1e18)
    assert partition_children.last_voids == []
    assert unary_union(list(seam.values())).equals(mask)

    void = partition_children(mask, sources, min_void_m2=1.0)
    assert len(partition_children.last_voids) == 1
    assert partition_children.last_voids[0]["area_m2"] > 1.0
    assert unary_union(list(void.values())).equals(unary_union([sources["A"], sources["B"]]))
    # the void does not count as a residual
    assert partition_children.last_residual_m2 < 1.0


def test_national_seam_ring_is_closed_and_large_ring_is_declared_void():
    from apps.catalog.t2_forma.derivacion import close_national_seams

    def ring_region(outer, hole):
        return Polygon(outer.exterior.coords, [hole.exterior.coords])

    left = box(0, 0, 1, 1)
    # one region with a tiny ring and a big ring (deg: 1e-4 deg ~ 11 m -> tiny; 0.1 deg -> void)
    tiny = box(0.5, 0.5, 0.5001, 0.5001)
    big = box(0.2, 0.2, 0.3, 0.3)
    region = Polygon(left.exterior.coords, [tiny.exterior.coords, big.exterior.coords])
    nodes = {
        "macro": {"M": _node("M", "macro", None, left, 1)},
        "region": {"R": _node("R", "region", "M", left, 2)},
        "n1": {"R_1": _node("R_1", "n1", "R", left, 3)},
        "n1_5": {"R_1.1": _node("R_1.1", "n1_5", "R_1", left, 4)},
        "n2": {"R_1.1.1": _node("R_1.1.1", "n2", "R_1.1", left, 5)},
    }
    artifact = T2Artifact(Path("fixture.zip"), "fixture", nodes)
    nodes["region"]["R"].geom_original = _multi(region)
    nodes["n2"]["R_1.1.1"].geom_original = _multi(left)
    derive_geometries(artifact)

    assert len(artifact.huecos_nacionales) == 1
    assert artifact.huecos_nacionales[0]["area_m2"] > 10_000
    final = nodes["region"]["R"].geom
    assert len(final.geoms) == 1 and len(final.geoms[0].interiors) == 1
    assert nodes["n2"]["R_1.1.1"].geom.equals(final)
