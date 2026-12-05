"""Unit tests for Module M2 (spec_unit_parser) including TRAP-19 conflict arbitration."""

from __future__ import annotations

import unittest

from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService


class TestSpecUnitParser(unittest.TestCase):
    def setUp(self) -> None:
        self.cleaner = SkuCodeCleanerService()
        self.parser = SpecUnitParserService()

    def test_trap19_explicit_labeled_voltage_wins_conflict_arbitration(self) -> None:
        """TRAP-19: Conflicting voltage tokens arbitrate by source priority and emit audit conflict."""
        bundle = self.parser.parse_text("LC1D25M7C 电压:DC24V AC220V 25A")
        self.assertEqual(bundle.dimensions["voltage_v"].canonical_value, 24.0)
        self.assertEqual(bundle.dimensions["voltage_type"].canonical_value, "DC")
        self.assertEqual(bundle.dimensions["current_a"].canonical_value, 25.0)

        conflict_keys = {c.dimension_key for c in bundle.conflicts}
        self.assertIn("voltage_v", conflict_keys)
        self.assertIn("voltage_type", conflict_keys)
        v_conflict = next(c for c in bundle.conflicts if c.dimension_key == "voltage_v")
        self.assertEqual(v_conflict.winning_value, 24.0)
        self.assertEqual(v_conflict.discarded_value, 220.0)
        self.assertIn("priority_precedence", v_conflict.arbitration_reason)

    def test_metric_thread_length_material_and_tolerance_parsing(self) -> None:
        """Metric thread pitch, length, tolerance, and stainless material parse into SI values."""
        bundle = self.parser.parse_text("MISUMI CBE8-25 M8X1.25 L25MM ±0.02MM SS304")
        flat = bundle.to_flat_specs()
        self.assertEqual(flat["thread_metric_mm"], 8.0)
        self.assertEqual(flat["thread_pitch_mm"], 1.25)
        self.assertEqual(flat["length_mm"], 25.0)
        self.assertEqual(flat["tolerance_mm"], 0.02)
        self.assertEqual(flat["material"], "SUS304")
        self.assertEqual(len(bundle.conflicts), 0)

    def test_imperial_fraction_and_pressure_unit_conversions(self) -> None:
        """Imperial fractions convert to mm and bar/PSI pressure converts to MPa."""
        bundle = self.parser.parse_text('SMC KQ2H08 1/2" 16BAR OD8MM')
        flat = bundle.to_flat_specs()
        self.assertEqual(flat["thread_inch"], "1/2")
        self.assertAlmostEqual(float(flat["nominal_mm"]), 12.7, places=2)
        self.assertAlmostEqual(float(flat["pressure_mpa"]), 1.6, places=2)
        self.assertEqual(flat["od_mm"], 8.0)

    def test_equal_priority_diameter_conflict_uses_deterministic_span_order(self) -> None:
        """Equal-priority conflicting dimensions choose earliest span deterministically."""
        bundle = self.parser.parse_text("OD25MM OD52MM")
        self.assertEqual(bundle.dimensions["od_mm"].canonical_value, 25.0)
        self.assertEqual(len(bundle.conflicts), 1)
        self.assertIn("equal_priority_earliest_span", bundle.conflicts[0].arbitration_reason)

    def test_fullwidth_mixed_query_via_cleaner_handoff(self) -> None:
        """Module M1 CleanedCodeResult hands off cleanly to Module M2 parser."""
        cleaned = self.cleaner.clean_query("Ｐ／Ｎ：　Ｍ８×１．２５　１／２＂　Φ２５ｍｍ　±０．０２ｍｍ")
        bundle = self.parser.parse_cleaned_result(cleaned)
        flat = bundle.to_flat_specs()
        self.assertEqual(flat["thread_metric_mm"], 8.0)
        self.assertEqual(flat["thread_pitch_mm"], 1.25)
        self.assertEqual(flat["thread_inch"], "1/2")
        self.assertEqual(flat["od_mm"], 25.0)
        self.assertEqual(flat["tolerance_mm"], 0.02)

    def test_compatibility_report_flags_hard_voltage_mismatch(self) -> None:
        """Mismatched coil voltage triggers hard_conflict and depresses compatibility score."""
        bundle = self.parser.parse_text("DC24V 25A")
        dc_report = self.parser.evaluate_compatibility(
            bundle, {"voltage_v": 24.0, "voltage_type": "DC", "current_a": 25.0}
        )
        ac_report = self.parser.evaluate_compatibility(
            bundle, {"voltage_v": 220.0, "voltage_type": "AC", "current_a": 25.0}
        )
        self.assertFalse(dc_report.hard_conflict)
        self.assertGreater(dc_report.compatibility_score, 0.95)
        self.assertTrue(ac_report.hard_conflict)
        self.assertLess(ac_report.compatibility_score, 0.3)


if __name__ == "__main__":
    unittest.main()
