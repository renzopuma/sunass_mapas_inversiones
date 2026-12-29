"""Fast contract checks for the original T2 reader and derivation."""

from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from pyproj import Geod
from shapely.geometry import Polygon
from apps.catalog.t2_forma.derivacion import (
    OFFICIAL_ORDER,
    classify_population,
    derive_geometries,
    partition_children,
    read_artifact,
    read_ccpp_zip,
)


T2_ZIP = Path("data/local/t2_colab/resultados_T2.zip")
CCPP_ZIP = Path("data/local/t2_colab/t2_paquete.zip")


def _geod_polygon_area(geod, geometry):
    if geometry.is_empty:
        return 0.0
    if geometry.geom_type == "Polygon":
        return abs(geod.geometry_area_perimeter(geometry)[0])
    if geometry.geom_type == "MultiPolygon":
        return sum(_geod_polygon_area(geod, part) for part in geometry.geoms)
    if geometry.geom_type == "GeometryCollection":
        return sum(_geod_polygon_area(geod, part) for part in geometry.geoms)
    return 0.0


def test_partition_is_disjoint_and_closes_slivers():
    parent = Polygon([(0, 0), (2, 0), (2, 1), (0, 1), (0, 0)])
    children = {
        "B": Polygon([(1, -0.01), (2.01, -0.01), (2.01, 1.01), (1, 1.01), (1, -0.01)]),
        "A": Polygon([(-0.01, -0.01), (1.01, -0.01), (1.01, 1.01), (-0.01, 1.01), (-0.01, -0.01)]),
    }
    result = partition_children(parent, children)
    assert all(geometry.is_valid and not geometry.is_empty for geometry in result.values())
    assert abs(sum(geometry.area for geometry in result.values()) - parent.area) < 1e-12
    assert result["A"].intersection(result["B"]).area == 0


def test_population_thresholds_are_observed_population():
    assert classify_population(15_000) == "urbana"
    assert classify_population(2_000) == "pequeña_ciudad"
    assert classify_population(1_999) == "otros"
    assert classify_population(None) == "otros"


@pytest.mark.skipif(not T2_ZIP.is_file(), reason="no está disponible el ZIP T2 contractual")
def test_real_artifact_counts_and_promoted_terminal_ids():
    artifact = read_artifact(T2_ZIP)
    assert {level: len(artifact.nodes[level]) for level in OFFICIAL_ORDER} == {
        "macro": 5,
        "region": 26,
        "n1": 130,
        "n1_5": 650,
        "n2": 2_434,
    }
    promoted = [node for node in artifact.nodes["n2"].values() if node.es_terminal_promovido]
    assert len(promoted) == 204
    assert all(node.id == f"{node.padre_id}.1" for node in promoted)
    assert all(node.geom_original.wkb == artifact.nodes["n1_5"][node.padre_id].geom_original.wkb for node in promoted)


@pytest.mark.skipif(not T2_ZIP.is_file(), reason="no está disponible el ZIP T2 contractual")
def test_real_derived_geometries_have_no_invalid_or_large_sibling_overlap():
    artifact = derive_geometries(read_artifact(T2_ZIP))
    geod = Geod(ellps="WGS84")
    max_overlap_m2 = 0.0
    max_closure_m2 = 0.0
    max_closure_case = None
    for index, parent_level in enumerate(OFFICIAL_ORDER[:-1]):
        child_level = OFFICIAL_ORDER[index + 1]
        for parent in artifact.nodes[parent_level].values():
            children = sorted(
                [node for node in artifact.nodes[child_level].values() if node.padre_id == parent.id],
                key=lambda node: node.id,
            )
            assert all(node.geom.is_valid and not node.geom.is_empty for node in children)
            union_children = children[0].geom
            for child in children[1:]:
                union_children = union_children.union(child.geom)
            closure = parent.geom.symmetric_difference(union_children)
            if not closure.is_empty:
                closure_m2 = _geod_polygon_area(geod, closure)
                if closure_m2 > max_closure_m2:
                    max_closure_m2 = closure_m2
                    max_closure_case = (parent_level, parent.id, child_level)
            if parent_level == "macro":
                # Sibling regions overlap in the source (`geo_prof_2`, up to ~468 m2); the contract only requires N2/N1.5/N1.
                continue
            for left_index, left in enumerate(children):
                for right in children[left_index + 1 :]:
                    intersection = left.geom.intersection(right.geom)
                    if intersection.is_empty:
                        continue
                    polygon_area = _geod_polygon_area(geod, intersection)
                    max_overlap_m2 = max(max_overlap_m2, polygon_area)
    assert max_overlap_m2 <= 1.0
    assert max_closure_m2 <= 1.0, (max_closure_m2, max_closure_case)


def test_ccpp_reader_reads_only_geojson_data(tmp_path):
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "X1",
                "properties": {"id_ccpp": "X1", "poblacion": 15_000},
                "geometry": {"type": "Point", "coordinates": [-70.0, -15.0]},
            }
        ],
    }
    zip_path = tmp_path / "ccpp.zip"
    with ZipFile(zip_path, "w") as archive:
        archive.writestr("insumos/ccpp_arcgis_completo.geojson", json.dumps(payload))
    points = read_ccpp_zip(zip_path)
    assert [(point.ccpp_id, point.poblacion, point.x, point.y) for point in points] == [
        ("X1", 15_000, -70.0, -15.0)
    ]
