"""Unit tests for N2 zonal rainfall granularity in ``apps/catalog/rainfall_zonal.py``."""

from __future__ import annotations

import inspect
import unittest
from types import SimpleNamespace

import numpy as np
import shapely

from apps.catalog import rainfall_zonal as rz


def _grid_transform(x0: float, y0: float, dx: float, dy: float) -> SimpleNamespace:
    return SimpleNamespace(a=dx, e=-dy, c=x0, f=y0)


class TestRainfallZonalN2(unittest.TestCase):
    """Verify 0.05° fine-grid zonal computation preserves distinct N2 values."""

    def setUp(self) -> None:
        # Two adjacent 0.10° x 0.10° N2 polygons sharing the same N1.5 parent.
        self.n2_west = shapely.box(-76.00, -12.00, -75.90, -11.90)
        self.n2_east = shapely.box(-75.90, -12.00, -75.80, -11.90)
        self.geoms = [self.n2_west, self.n2_east]
        self.levels = {
            "n2": (["ICA_1.1.1", "ICA_1.1.2"], ["ICA_1.1", "ICA_1.1"]),
            "n1_5": (["ICA_1.1"], ["ICA_1"]),
        }

    def test_fine_grid_005_produces_distinct_n2_values_no_parent_averaging(self) -> None:
        # CHIRPS-like 0.05° grid: 4 columns x 2 rows over [-76.00, -75.80] x [-12.00, -11.90]
        transform = _grid_transform(x0=-76.00, y0=-11.90, dx=0.05, dy=0.05)
        height, width = 2, 4
        ov = rz.build_overlaps(self.geoms, transform, height, width)

        # West half receives 10.0 mm/day, East half receives 45.0 mm/day
        daily = np.array(
            [
                [10.0, 10.0, 45.0, 45.0],
                [10.0, 10.0, 45.0, 45.0],
            ],
            dtype=np.float64,
        ).ravel()
        baseline = np.array([12.0, 15.0], dtype=np.float64)

        rows = rz.compute_hierarchy(
            self.levels,
            ov,
            daily,
            baseline,
            min_valid_area_pct=50.0,
        )

        self.assertEqual(rz.verify_rows(rows), [])
        n2_by_id = {r["node_id"]: r for r in rows["n2"]}
        self.assertAlmostEqual(n2_by_id["ICA_1.1.1"]["value_mm"], 10.0, places=6)
        self.assertAlmostEqual(n2_by_id["ICA_1.1.2"]["value_mm"], 45.0, places=6)
        self.assertGreater(
            abs(n2_by_id["ICA_1.1.2"]["value_mm"] - n2_by_id["ICA_1.1.1"]["value_mm"]),
            30.0,
        )

        # Parent N1.5 is the area-weighted average (~27.5 mm), not forced back onto N2 children
        n15_val = rows["n1_5"][0]["value_mm"]
        self.assertAlmostEqual(n15_val, 27.5, places=3)

    def test_coarse_grid_050_collapses_adjacent_n2_polygons(self) -> None:
        # CPC-like 0.50° grid: single cell covers both adjacent 0.10° N2 polygons
        transform = _grid_transform(x0=-76.25, y0=-11.75, dx=0.50, dy=0.50)
        ov = rz.build_overlaps(self.geoms, transform, height=1, width=1)
        daily = np.array([27.5], dtype=np.float64)
        baseline = np.array([13.5, 13.5], dtype=np.float64)

        rows = rz.compute_hierarchy(
            self.levels,
            ov,
            daily,
            baseline,
            min_valid_area_pct=50.0,
        )
        n2_by_id = {r["node_id"]: r for r in rows["n2"]}
        self.assertAlmostEqual(
            n2_by_id["ICA_1.1.1"]["value_mm"],
            n2_by_id["ICA_1.1.2"]["value_mm"],
            places=6,
        )

    def test_optional_centroid_or_max_sampling_interface(self) -> None:
        """Document and verify optional N2 sampling mode (`areal` vs `centroid`/`max`).

        Expected Wave 1 (T5.1) interface if sub-cell centroid/max sampling is added:
        - `zonal_sums(ov, values, sampling="areal" | "centroid" | "max")` or
        - `build_overlaps(..., sampling="areal" | "centroid")`.
        """
        sig_zonal = inspect.signature(rz.zonal_sums)
        sig_overlaps = inspect.signature(rz.build_overlaps)
        if "sampling" not in sig_zonal.parameters and "sampling" not in sig_overlaps.parameters:
            self.skipTest(
                "Optional centroid/max sampling mode not yet exposed on zonal_sums/build_overlaps"
            )

        transform = _grid_transform(x0=-76.00, y0=-11.90, dx=0.05, dy=0.05)
        daily = np.array(
            [
                [10.0, 20.0, 30.0, 40.0],
                [10.0, 20.0, 30.0, 40.0],
            ],
            dtype=np.float64,
        ).ravel()
        ov = rz.build_overlaps(self.geoms, transform, 2, 4)
        if "sampling" in sig_zonal.parameters:
            num, den, _ = rz.zonal_sums(ov, daily, sampling="centroid")
            vals = num / den
            self.assertEqual(len(vals), 2)
            self.assertNotAlmostEqual(vals[0], vals[1], places=6)


if __name__ == "__main__":
    unittest.main()
