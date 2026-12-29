from django.test import SimpleTestCase

from apps.ingestion.management.commands.process_landsat_ccpp import normalized_difference, scaled


class LandsatProcessingMathTests(SimpleTestCase):
    def test_reflectance_scaling_and_normalized_difference_are_bounded(self):
        self.assertAlmostEqual(scaled(10000), 0.075)
        self.assertAlmostEqual(normalized_difference(0.6, 0.2), 0.5)
        self.assertIsNone(normalized_difference(0.0, 0.0))
        self.assertEqual(normalized_difference(10.0, -1.0), 1.0)
