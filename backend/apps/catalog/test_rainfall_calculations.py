from datetime import date

from django.test import SimpleTestCase

from apps.catalog.rainfall import (
    calculate_indices,
    climatology_day_of_year,
    within_climatology_window,
)


class RainfallKpiCalculationTests(SimpleTestCase):
    def test_variation_is_relative_to_same_product_baseline_and_zero_is_measured(self):
        result = calculate_indices(0.0, [2.0, 2.0, 4.0], statistic="median")

        self.assertEqual(result["value_mm"], 0.0)
        self.assertEqual(result["baseline"], 2.0)
        self.assertEqual(result["anomaly"], -2.0)
        self.assertEqual(result["anomaly_pct"], -100.0)
        self.assertEqual(result["ratio"], 0.0)
        self.assertEqual(result["quality"], "VALID")

    def test_zero_or_low_baseline_does_not_emit_infinite_relative_variation(self):
        for baseline in ([0.0, 0.0], [0.05, 0.05, 0.1]):
            result = calculate_indices(1.0, baseline, low_baseline_threshold_mm=0.1)
            self.assertIsNone(result["anomaly_pct"])
            self.assertIsNone(result["ratio"])
            self.assertEqual(result["quality"], "BAJO_BASELINE")
            self.assertEqual(result["classification"], "base_baja")

    def test_missing_history_keeps_measured_value_but_marks_kpi_unavailable(self):
        result = calculate_indices(3.0, [])

        self.assertEqual(result["value_mm"], 3.0)
        self.assertIsNone(result["baseline"])
        self.assertIsNone(result["anomaly_pct"])
        self.assertEqual(result["quality"], "SIN_HISTORICO")

    def test_leap_day_maps_to_february_28_and_window_wraps_year(self):
        self.assertEqual(climatology_day_of_year(date(2024, 2, 29)), 59)
        self.assertTrue(within_climatology_window(date(2025, 1, 1), date(2024, 12, 26), 7))
