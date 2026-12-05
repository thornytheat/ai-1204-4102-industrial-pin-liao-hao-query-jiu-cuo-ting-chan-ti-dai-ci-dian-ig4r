"""Unit tests for Module M1 (sku_code_cleaner) including TRAP-45 character offset map."""

from __future__ import annotations

import unittest

from b2b_part_normalizer.core.catalog_store import InvalidRequestError
from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService


class TestSkuCodeCleaner(unittest.TestCase):
    def setUp(self) -> None:
        self.service = SkuCodeCleanerService()

    def test_trap45_fullwidth_and_zero_width_offset_map_alignment(self) -> None:
        """TRAP-45: Full-width punctuation, em-dashes, and zero-width chars preserve exact raw offsets."""
        raw = "料号: ＳＫＦ\u200b－６２０５／２Ｚ 轴承"
        result = self.service.clean_query(raw)

        self.assertEqual(result.stripped_prefix, "料号:")
        self.assertEqual(result.detected_brand, "SKF")
        self.assertEqual(result.primary_code, "SKF-6205-2Z")
        self.assertEqual(result.compact_code, "SKF62052Z")
        self.assertEqual(len(result.offset_map), len(result.normalized_text))
        self.assertTrue(any("dropped_zero_width" in w for w in result.warnings))

        first_seg = result.segments[0]
        raw_start, raw_end, raw_slice = self.service.project_span_to_raw(
            result, first_seg.norm_start, first_seg.norm_end
        )
        self.assertEqual(raw[raw_start:raw_end], raw_slice)
        self.assertIn("ＳＫＦ", raw_slice)
        self.assertIn("６２０５", raw_slice)

    def test_hyphen_and_slash_variants_collapse_deterministically(self) -> None:
        """Multiple Unicode dashes and slashes collapse to single canonical hyphens."""
        r1 = self.service.clean_query("P/N: 6205—2Z")
        r2 = self.service.clean_query("PN: 6205／2Z")
        r3 = self.service.clean_query("6205--2Z")

        self.assertEqual(r1.primary_code, "6205-2Z")
        self.assertEqual(r2.primary_code, "6205-2Z")
        self.assertEqual(r3.primary_code, "6205-2Z")
        self.assertEqual(r1.compact_code, r2.compact_code)
        self.assertEqual(r2.compact_code, r3.compact_code)

    def test_brand_prefix_attachment_and_segment_classification(self) -> None:
        """Detected standalone brand token attaches to unbranded primary SKU token."""
        result = self.service.clean_query("SMC KQ2H08-02AS OD8mm 1.0MPa")
        self.assertEqual(result.detected_brand, "SMC")
        self.assertEqual(result.primary_code, "SMC-KQ2H08-02AS")
        kinds = {seg.text: seg.token_kind for seg in result.segments}
        self.assertEqual(kinds["SMC"], "brand")
        self.assertEqual(kinds["KQ2H08-02AS"], "part_code")
        self.assertEqual(kinds["OD8MM"], "spec")

    def test_empty_and_separator_only_query_emits_warning(self) -> None:
        """Separator-only dirty input produces empty compact_code with explicit warning."""
        result = self.service.clean_query("   ---///\u200b   ")
        self.assertEqual(result.compact_code, "")
        self.assertIn("empty_part_code_after_cleaning", result.warnings)

    def test_batch_cleaning_and_diagnostics_summary(self) -> None:
        """Batch cleaner preserves input ordering and produces provenance diagnostics."""
        batch = self.service.clean_batch(["MODEL# E2E-X5ME1-2M", "SKF 6205-2RS1"])
        self.assertEqual(len(batch), 2)
        self.assertEqual(batch[0].stripped_prefix, "MODEL#")
        self.assertEqual(batch[1].primary_code, "SKF-6205-2RS1")
        diag = self.service.summarize_diagnostics(batch[0])
        self.assertEqual(diag["primary_code"], "E2E-X5ME1-2M")
        self.assertGreater(diag["segment_count"], 0)

    def test_invalid_non_string_query_rejected(self) -> None:
        """Non-string input raises InvalidRequestError."""
        with self.assertRaises(InvalidRequestError):
            self.service.clean_query(12345)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
