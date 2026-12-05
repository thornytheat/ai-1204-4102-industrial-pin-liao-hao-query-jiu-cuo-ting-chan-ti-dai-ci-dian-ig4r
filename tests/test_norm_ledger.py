"""Unit tests for Module M7 (norm_ledger) SQLite WAL audit ledger and rollback reconciliation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.catalog_matcher.service import CatalogMatcherService
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService
from b2b_part_normalizer.norm_ledger.service import NormLedgerService
from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class TestNormLedger(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_norm_ledger_")
        root = Path(self._tmp.name)
        db_path = root / "ledger.db"
        self.snapshots = AliasSnapshotService(db_path=db_path, snapshot_dir=root / "snapshots")
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)
        self.matcher = CatalogMatcherService(
            cleaner=SkuCodeCleanerService(),
            spec_parser=SpecUnitParserService(),
            snapshots=self.snapshots,
            eol_service=EolSubstituteService(self.snapshots),
            typo_corrector=TypoCorrectorService(),
        )
        self.ledger = NormLedgerService(db_path=db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_record_intent_persists_wal_row_with_snapshot_hash_and_hops(self) -> None:
        """Recording an intent persists snapshot hash, substitution hops, and path in SQLite WAL."""
        intent = self.matcher.normalize_query("P/N: 6205-2RS1 SKF", query_id="Q-L1", buyer_org="plant-a")
        rec = self.ledger.record_intent(intent)
        self.assertGreater(rec.ledger_id, 0)
        self.assertEqual(rec.query_id, "Q-L1")
        self.assertEqual(rec.terminal_sku, "SKF-6205-2RSH")
        self.assertEqual(rec.substitution_hops, 1)
        self.assertEqual(rec.substitution_path, ("SKF-6205-2RS1", "SKF-6205-2RSH"))

    def test_record_switch_and_rollback_events_create_audit_trail(self) -> None:
        """Snapshot activation and rollback receipts are durably stored in snapshot_audit_events."""
        sw = self.snapshots.activate_snapshot("mro-dict-2026.06-v2", operator="ops-1", reason="release_v2")
        ev1 = self.ledger.record_switch_receipt(sw)
        rb = self.snapshots.rollback_snapshot(operator="ops-1", reason="revert_v2")
        ev2 = self.ledger.record_rollback_receipt(rb)

        self.assertEqual(ev1.event_type, "SNAPSHOT_ACTIVATE")
        self.assertEqual(ev2.event_type, "SNAPSHOT_ROLLBACK")
        events = self.ledger.list_snapshot_events(limit=10)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].to_snapshot_id, "mro-dict-2026.01-v1")

    def test_rollback_reconciliation_detects_terminal_sku_drift(self) -> None:
        """Reconciling queries logged under v2 after rolling back to v1 reports exact drifted SKUs."""
        self.snapshots.activate_snapshot("mro-dict-2026.06-v2")
        q1 = self.matcher.normalize_query("P/N: 6205-2RS1 SKF", query_id="Q-R1", buyer_org="plant-a")
        q2 = self.matcher.normalize_query("SKF 6205-2Z", query_id="Q-R2", buyer_org="plant-a")
        self.ledger.record_intent(q1)
        self.ledger.record_intent(q2)

        rb = self.snapshots.rollback_snapshot(target_snapshot_id="mro-dict-2026.01-v1")
        self.ledger.record_rollback_receipt(rb)
        report = self.ledger.reconcile_snapshot_change(
            baseline_snapshot_id="mro-dict-2026.06-v2",
            target_snapshot_id="mro-dict-2026.01-v1",
            replay_fn=lambda q, qid, org: self.matcher.normalize_query(q, query_id=qid, buyer_org=org, use_cache=False),
        )
        self.assertEqual(report.total_replayed, 2)
        self.assertEqual(report.drifted_count, 1)
        drift = report.drifted_items[0]
        self.assertEqual(drift.query_id, "Q-R1")
        self.assertEqual(drift.previous_terminal_sku, "SKF-6205-2RSH-C3")
        self.assertEqual(drift.current_terminal_sku, "SKF-6205-2RSH")

    def test_list_records_filters_by_status_and_buyer_org(self) -> None:
        """Ledger query supports independent filtering by status and buyer_org."""
        i1 = self.matcher.normalize_query("SKF 6205-2Z", query_id="Q-F1", buyer_org="org-east")
        i2 = self.matcher.normalize_query("UNKNOWN-9999-ZZZ", query_id="Q-F2", buyer_org="org-west")
        self.ledger.record_intent(i1)
        self.ledger.record_intent(i2)

        west_only = self.ledger.list_records(buyer_org="org-west")
        self.assertEqual(len(west_only), 1)
        self.assertEqual(west_only[0].status, "unmatched_zero_hit")

        resolved_only = self.ledger.list_records(status="resolved")
        self.assertEqual(len(resolved_only), 1)
        self.assertEqual(resolved_only[0].query_id, "Q-F1")

    def test_summarize_aggregates_conflicts_cycles_and_cache_hits(self) -> None:
        """Summary aggregates total records, substitutions, conflicts, cycles, and cache hits."""
        self.snapshots.activate_snapshot("mro-dict-2026.06-v2")
        for idx, query in enumerate(
            [
                "SKF 6205-2Z",
                "SKF 6205-2Z",
                "PARKER OR214-V75 OD30mm",
                "LC1D25M7C 电压:DC24V AC220V 25A",
            ],
            1,
        ):
            self.ledger.record_intent(self.matcher.normalize_query(query, query_id=f"Q-S{idx}"))

        summary = self.ledger.summarize()
        self.assertEqual(summary.total_records, 4)
        self.assertEqual(summary.cache_hit_count, 1)
        self.assertEqual(summary.total_cycles_detected, 1)
        self.assertGreaterEqual(summary.total_unit_conflicts, 1)

    def test_export_audit_bundle_returns_serializable_structure(self) -> None:
        """export_audit_bundle returns summary, recent_records, and snapshot_events dicts."""
        self.ledger.record_intent(self.matcher.normalize_query("SKF 6205-2Z", query_id="Q-B1"))
        bundle = self.ledger.export_audit_bundle(limit=10)
        self.assertEqual(bundle["summary"]["total_records"], 1)
        self.assertEqual(len(bundle["recent_records"]), 1)
        self.assertIsInstance(bundle["snapshot_events"], list)


if __name__ == "__main__":
    unittest.main()
