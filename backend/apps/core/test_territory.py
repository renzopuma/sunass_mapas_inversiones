import unittest

from apps.core.territory import (
    LIMA_METROPOLITANA_CALLAO,
    LIMA_REGION_NORTE,
    LIMA_REGION_SUR,
    canonical_region,
    departments_for_region,
    normalize_text,
)


class TerritoryNormalizationTests(unittest.TestCase):
    def test_departments_for_region_keeps_callao_for_canonical_lima_metropolitana(self):
        self.assertEqual(
            departments_for_region(LIMA_METROPOLITANA_CALLAO),
            {"LIMA", "CALLAO"},
        )
        self.assertEqual(departments_for_region("LIMA METROPOLITANA"), {"LIMA", "CALLAO"})
        self.assertEqual(departments_for_region(LIMA_REGION_NORTE), {"LIMA"})
        self.assertEqual(departments_for_region(LIMA_REGION_SUR), {"LIMA"})
        self.assertEqual(departments_for_region("Apurímac"), {"APURIMAC"})

    def test_canonical_region_splits_lima_provinces_and_merges_callao(self):
        self.assertEqual(canonical_region("Callao"), LIMA_METROPOLITANA_CALLAO)
        self.assertEqual(canonical_region("Lima"), LIMA_METROPOLITANA_CALLAO)
        self.assertEqual(canonical_region("Lima", "Huaral"), LIMA_REGION_NORTE)
        self.assertEqual(canonical_region("Lima", "Cañete"), LIMA_REGION_SUR)
        self.assertEqual(canonical_region("Piura"), "PIURA")

    def test_normalize_text_strips_diacritics_and_whitespace(self):
        self.assertEqual(normalize_text("  Apurímac  "), "APURIMAC")
        self.assertEqual(normalize_text(None), "")


if __name__ == "__main__":
    unittest.main()
