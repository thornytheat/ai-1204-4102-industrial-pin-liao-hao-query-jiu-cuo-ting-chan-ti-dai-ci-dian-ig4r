"""Unit tests for Module M3 (alias_snapshot) SQLite WAL + atomic JSON registry."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.core.catalog_store import (
    SnapshotNotFoundError,
    SnapshotValidationError,
)

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class TestAliasSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_alias_snap_")
        self.root = Path(self._tmp.name)
        self.service = AliasSnapshotService(
            db_path=self.root / "catalog.db",
            snapshot_dir=self.root / "snapshots",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_publish_creates_atomic_json_artifact_and_deterministic_hash(self) -> None:
        """Publishing writes immutable JSON with deterministic SHA-256 hash."""
        m1 = self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.assertTrue(Path(m1.file_path).is_file())
        self.assertTrue(m1.is_active)
        self.assertEqual(len(m1.snapshot_hash), 64)

        m1_republish = self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=False)
        self.assertEqual(m1.snapshot_hash, m1_republish.snapshot_hash)

    def test_atomic_activation_updates_sqlite_and_pointer_file(self) -> None:
        """Activating v2 replaces v1 atomically in SQLite WAL and active_pointer.json."""
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)

        receipt = self.service.activate_snapshot("mro-dict-2026.06-v2", operator="qa", reason="upgrade")
        self.assertEqual(receipt.from_snapshot_id, "mro-dict-2026.01-v1")
        self.assertEqual(receipt.to_snapshot_id, "mro-dict-2026.06-v2")
        self.assertNotEqual(receipt.from_hash, receipt.to_hash)

        active = self.service.get_active_snapshot()
        self.assertEqual(active.snapshot_id, "mro-dict-2026.06-v2")
        pointer = json.loads((self.root / "snapshots" / "active_pointer.json").read_text(encoding="utf-8"))
        self.assertEqual(pointer["active_snapshot_id"], "mro-dict-2026.06-v2")

    def test_rollback_restores_previous_snapshot_and_records_history(self) -> None:
        """Rollback without explicit target restores previous active snapshot from history."""
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)
        self.service.activate_snapshot("mro-dict-2026.06-v2", operator="qa", reason="upgrade")

        rb = self.service.rollback_snapshot(operator="qa", reason="revert_bad_eol")
        self.assertEqual(rb.rolled_back_from, "mro-dict-2026.06-v2")
        self.assertEqual(rb.restored_snapshot_id, "mro-dict-2026.01-v1")
        self.assertEqual(self.service.get_active_snapshot().snapshot_id, "mro-dict-2026.01-v1")

        history = self.service.get_switch_history()
        self.assertGreaterEqual(len(history), 3)
        self.assertEqual(history[0]["action_type"], "ROLLBACK")

    def test_direct_alias_lookup_reflects_active_snapshot(self) -> None:
        """Direct alias resolution reflects aliases present in the active snapshot."""
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.service.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)

        self.assertEqual(self.service.resolve_direct_alias("6205/2Z"), "SKF-6205-2Z")
        self.assertIsNone(self.service.resolve_direct_alias("LC1D25M7N"))

        self.service.activate_snapshot("mro-dict-2026.06-v2")
        self.assertEqual(self.service.resolve_direct_alias("LC1D25M7N"), "SCHNEIDER-LC1D25M7N")

    def test_validation_rejects_dangling_alias_or_eol_target(self) -> None:
        """Referential integrity validation rejects aliases or EOL links to missing SKUs."""
        bad_payload = {
            "snapshot_id": "bad-snap-01",
            "version_tag": "v0",
            "parts": [{"canonical_sku": "SKF-6205-2Z", "brand": "SKF", "category": "bearing", "title": "t", "lifecycle_status": "ACTIVE"}],
            "aliases": [{"alias_code": "X1", "canonical_sku": "MISSING-SKU", "source": "test"}],
            "eol_links": [],
        }
        with self.assertRaises(SnapshotValidationError):
            self.service.publish_snapshot(bad_payload)

    def test_activating_unknown_snapshot_raises_not_found(self) -> None:
        """Activating a non-existent snapshot raises SnapshotNotFoundError."""
        with self.assertRaises(SnapshotNotFoundError):
            self.service.activate_snapshot("non-existent-v99")


if __name__ == "__main__":
    unittest.main()
