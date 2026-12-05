"""Unit tests for Module M6 (catalog_matcher) including TRAP-50 and TRAP-54."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.catalog_matcher.service import CatalogMatcherService
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService
from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class TestCatalogMatcher(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_cat_match_")
        root = Path(self._tmp.name)
        self.cleaner = SkuCodeCleanerService()
        self.spec_parser = SpecUnitParserService()
        self.snapshots = AliasSnapshotService(
            db_path=root / "catalog.db",
            snapshot_dir=root / "snapshots",
        )
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)
        self.eol = EolSubstituteService(self.snapshots)
        self.typo = TypoCorrectorService()
        self.matcher = CatalogMatcherService(
            cleaner=self.cleaner,
            spec_parser=self.spec_parser,
            snapshots=self.snapshots,
            eol_service=self.eol,
            typo_corrector=self.typo,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_trap50_multichannel_fusion_penalizes_hard_voltage_mismatch(self) -> None:
        """TRAP-50: Multi-channel code+spec fusion ranks DC24V contactor above AC220V on DC24V query."""
        intent = self.matcher.normalize_query("SCHNEIDER LC1D25BDC DC24V 25A")
        self.assertEqual(intent.status, "resolved")
        self.assertEqual(intent.resolved_sku, "SCHNEIDER-LC1D25BDC")
        self.assertEqual(intent.terminal_sku, "SCHNEIDER-LC1D25BDC")

        dc_cand = next(c for c in intent.candidates if c.canonical_sku == "SCHNEIDER-LC1D25BDC")
        ac_cand = next(c for c in intent.candidates if c.canonical_sku == "SCHNEIDER-LC1D25M7C")
        self.assertFalse(dc_cand.channels.hard_spec_conflict)
        self.assertTrue(ac_cand.channels.hard_spec_conflict)
        self.assertGreater(dc_cand.fused_score, ac_cand.fused_score + 0.3)

    def test_trap54_snapshot_hash_change_invalidates_normalization_cache(self) -> None:
        """TRAP-54: Activating v2 changes snapshot_hash, invalidating cached v1 EOL resolution immediately."""
        first = self.matcher.normalize_query("P/N: 6205-2RS1 SKF", query_id="Q-1")
        self.assertFalse(first.cache_hit)
        self.assertEqual(first.terminal_sku, "SKF-6205-2RSH")
        self.assertEqual(first.substitution_hops, 1)

        second = self.matcher.normalize_query("P/N: 6205-2RS1 SKF", query_id="Q-2")
        self.assertTrue(second.cache_hit)
        self.assertEqual(second.terminal_sku, "SKF-6205-2RSH")

        self.snapshots.activate_snapshot("mro-dict-2026.06-v2", operator="qa", reason="switch_v2")
        third = self.matcher.normalize_query("P/N: 6205-2RS1 SKF", query_id="Q-3")
        self.assertFalse(third.cache_hit)
        self.assertEqual(third.snapshot_id, "mro-dict-2026.06-v2")
        self.assertEqual(third.terminal_sku, "SKF-6205-2RSH-C3")
        self.assertEqual(third.substitution_hops, 2)
        self.assertGreaterEqual(self.matcher.cache_stats.epoch_invalidations, 1)

    def test_fullwidth_alias_with_ocr_typo_resolves_and_substitutes(self) -> None:
        """OCR-corrupted pneumatic fitting query recovers legacy SKU and hops to active successor."""
        intent = self.matcher.normalize_query("SMC KQ2HO8-O2S OD8mm 1.0MPa")
        self.assertEqual(intent.status, "substituted")
        self.assertEqual(intent.resolved_sku, "SMC-KQ2H08-02S")
        self.assertEqual(intent.terminal_sku, "SMC-KQ2H08-02AS")
        self.assertEqual(intent.substitution_hops, 1)

    def test_degraded_cyclic_eol_returns_degraded_status_with_diagnostic(self) -> None:
        """Query hitting v2 cyclic Parker O-ring returns degraded_cycle_detected safely."""
        self.snapshots.activate_snapshot("mro-dict-2026.06-v2")
        intent = self.matcher.normalize_query("PARKER OR214-V75 OD30mm")
        self.assertEqual(intent.status, "degraded_cycle_detected")
        self.assertTrue(intent.cycle_detected)
        self.assertTrue(any(d.startswith("eol_cycle:") for d in intent.diagnostics))

    def test_unmatched_unknown_part_returns_zero_hit_intent(self) -> None:
        """Unknown part number produces clean unmatched_zero_hit intent without exception."""
        intent = self.matcher.normalize_query("ZZZ-UNKNOWN-998877-QX")
        self.assertEqual(intent.status, "unmatched_zero_hit")
        self.assertIsNone(intent.resolved_sku)
        self.assertIsNone(intent.terminal_sku)
        self.assertEqual(intent.confidence, 0.0)

    def test_manual_cache_invalidation_resets_entries(self) -> None:
        """Explicit invalidate_cache clears live entries and increments invalidation counter."""
        self.matcher.normalize_query("6205-2Z")
        self.assertEqual(self.matcher.cache_stats.entries, 1)
        evicted = self.matcher.invalidate_cache()
        self.assertEqual(evicted, 1)
        self.assertEqual(self.matcher.cache_stats.entries, 0)


if __name__ == "__main__":
    unittest.main()
