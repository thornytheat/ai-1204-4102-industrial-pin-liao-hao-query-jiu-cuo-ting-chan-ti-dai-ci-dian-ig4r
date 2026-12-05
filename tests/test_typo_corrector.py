"""Unit tests for Module M5 (typo_corrector) including TRAP-43 empty-candidate safety."""

from __future__ import annotations

import unittest

from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService


class TestTypoCorrector(unittest.TestCase):
    def setUp(self) -> None:
        self.cleaner = SkuCodeCleanerService()
        self.corrector = TypoCorrectorService()
        self.vocab = {
            "SKF62052Z": "SKF-6205-2Z",
            "KQ2H0802S": "SMC-KQ2H08-02S",
            "KQ2H0802AS": "SMC-KQ2H08-02AS",
            "E2EX5ME12M": "OMRON-E2E-X5ME1-2M",
            "LC1D25M7C": "SCHNEIDER-LC1D25M7C",
        }

    def test_ocr_confusion_o_to_zero_costs_less_than_generic_substitution(self) -> None:
        """OCR confusion pairs O<->0 and I<->1 incur low weighted edit cost."""
        outcome = self.corrector.correct_code("KQ2HO8O2S", self.vocab)
        self.assertEqual(outcome.status, "typo_corrected")
        self.assertIsNotNone(outcome.best_candidate)
        assert outcome.best_candidate is not None
        self.assertEqual(outcome.best_candidate.canonical_sku, "SMC-KQ2H08-02S")
        self.assertAlmostEqual(outcome.best_candidate.weighted_distance, 0.5, places=3)
        self.assertEqual(len(outcome.best_candidate.edits), 2)

    def test_adjacent_transposition_damerau_recovery(self) -> None:
        """Adjacent swapped characters recover canonical SKU via Damerau transposition cost."""
        outcome = self.corrector.correct_code("LC1D52M7C", self.vocab)
        self.assertEqual(outcome.status, "typo_corrected")
        assert outcome.best_candidate is not None
        self.assertEqual(outcome.best_candidate.canonical_sku, "SCHNEIDER-LC1D25M7C")
        self.assertAlmostEqual(outcome.best_candidate.weighted_distance, 0.55, places=3)
        self.assertEqual(outcome.best_candidate.edits[0].op_type, "transpose")

    def test_trap43_zero_hit_unknown_code_returns_safe_unmatched_outcome(self) -> None:
        """TRAP-43: Unknown part code far outside edit threshold returns unmatched_zero_hit safely."""
        outcome = self.corrector.correct_code("ZZZUNKNOWN998877QX", self.vocab)
        self.assertEqual(outcome.status, "unmatched_zero_hit")
        self.assertIsNone(outcome.best_candidate)
        self.assertEqual(outcome.candidates, ())
        self.assertEqual(outcome.fallback_reason, "no_candidate_within_distance_threshold")

    def test_trap43_empty_query_and_empty_vocabulary_never_crash(self) -> None:
        """TRAP-43: Empty query string and empty catalog vocabulary both guard against empty-sequence crash."""
        empty_q = self.corrector.correct_code("   ---   ", self.vocab)
        self.assertEqual(empty_q.status, "unmatched_zero_hit")
        self.assertEqual(empty_q.fallback_reason, "empty_query_code")

        empty_v = self.corrector.correct_code("SKF62052Z", {})
        self.assertEqual(empty_v.status, "unmatched_zero_hit")
        self.assertEqual(empty_v.fallback_reason, "empty_catalog_vocabulary")

    def test_correct_cleaned_result_handles_branded_and_unbranded_tokens(self) -> None:
        """Module M1 CleanedCodeResult corrects OCR typo I->1 in Omron sensor part number."""
        cleaned = self.cleaner.clean_query("MODEL# E2E-X5MEI-2M M18 DC24V")
        outcome = self.corrector.correct_cleaned_result(cleaned, self.vocab)
        self.assertEqual(outcome.status, "typo_corrected")
        assert outcome.best_candidate is not None
        self.assertEqual(outcome.best_candidate.canonical_sku, "OMRON-E2E-X5ME1-2M")
        self.assertAlmostEqual(outcome.best_candidate.weighted_distance, 0.25, places=3)

    def test_explain_distance_returns_structured_edit_script(self) -> None:
        """Distance explanation returns exact weighted distance and edit operation records."""
        explanation = self.corrector.explain_distance("E2EX5MEI2M", "E2EX5ME12M")
        self.assertAlmostEqual(explanation["weighted_distance"], 0.25, places=3)
        self.assertEqual(explanation["edits"][0]["source_char"], "I")
        self.assertEqual(explanation["edits"][0]["target_char"], "1")


if __name__ == "__main__":
    unittest.main()
