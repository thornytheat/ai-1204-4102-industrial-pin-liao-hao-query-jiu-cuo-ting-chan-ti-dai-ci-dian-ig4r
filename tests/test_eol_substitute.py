"""Unit tests for Module M4 (eol_substitute) including TRAP-20 and TRAP-22."""

from __future__ import annotations

import itertools
import tempfile
import unittest
from pathlib import Path

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


class TestEolSubstitute(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_eol_sub_")
        root = Path(self._tmp.name)
        self.snapshots = AliasSnapshotService(
            db_path=root / "catalog.db",
            snapshot_dir=root / "snapshots",
        )
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v1.json", activate=True)
        self.snapshots.publish_snapshot_file(SAMPLE_DIR / "snapshot_v2.json", activate=False)
        self.eol = EolSubstituteService(self.snapshots)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_single_hop_and_multi_hop_substitution_tracks_active_snapshot(self) -> None:
        """Switching active snapshot from v1 to v2 extends SKF-6205-2RS1 from 1-hop to 2-hop successor."""
        res_v1 = self.eol.resolve_substitution("SKF-6205-2RS1")
        self.assertEqual(res_v1.status, "substituted_active")
        self.assertEqual(res_v1.hop_count, 1)
        self.assertEqual(res_v1.terminal_sku, "SKF-6205-2RSH")

        self.snapshots.activate_snapshot("mro-dict-2026.06-v2")
        res_v2 = self.eol.resolve_substitution("SKF-6205-2RS1")
        self.assertEqual(res_v2.status, "substituted_active")
        self.assertEqual(res_v2.hop_count, 2)
        self.assertEqual(res_v2.terminal_sku, "SKF-6205-2RSH-C3")

    def test_trap20_cyclic_eol_chain_detected_without_infinite_loop(self) -> None:
        """TRAP-20: Directed EOL cycle terminates cleanly with degraded_cycle_detected and cycle path."""
        self.snapshots.activate_snapshot("mro-dict-2026.06-v2")
        res = self.eol.resolve_substitution("PARKER-OR-214-V75")
        self.assertTrue(res.cycle_detected)
        self.assertEqual(res.status, "degraded_cycle_detected")
        self.assertIsNotNone(res.cycle_diagnostic)
        assert res.cycle_diagnostic is not None
        self.assertEqual(
            res.cycle_diagnostic.cycle_path,
            ("PARKER-OR-214-V75", "PARKER-OR-214-V80", "PARKER-OR-214-V75"),
        )

    def test_trap20_graph_health_audit_enumerates_all_cycles(self) -> None:
        """TRAP-20: Full graph audit reports 0 cycles on v1 and 1 cycle on v2."""
        health_v1 = self.eol.audit_graph_health(snapshot_id="mro-dict-2026.01-v1")
        health_v2 = self.eol.audit_graph_health(snapshot_id="mro-dict-2026.06-v2")
        self.assertEqual(health_v1.cycle_count, 0)
        self.assertEqual(health_v2.cycle_count, 1)
        self.assertIn("PARKER-OR-214-V75", health_v2.cycles[0].cycle_path)

    def test_trap22_order_independent_equivalence_merging(self) -> None:
        """TRAP-22: Merging equivalence pairs in every permutation yields identical canonical clusters."""
        pairs = [
            ("ALIAS-ALPHA", "ALIAS-BETA"),
            ("ALIAS-BETA", "SKF-6205-2Z"),
            ("ALIAS-GAMMA", "ALIAS-ALPHA"),
        ]
        baseline_sig: list[tuple[str, tuple[str, ...]]] | None = None
        for perm in itertools.permutations(pairs):
            clusters = self.eol.build_equivalence_clusters(extra_pairs=list(perm))
            signature = [(c.canonical_representative, c.members) for c in clusters]
            if baseline_sig is None:
                baseline_sig = signature
            else:
                self.assertEqual(signature, baseline_sig)

        target_cluster = next(
            c for c in self.eol.build_equivalence_clusters(extra_pairs=pairs) if "ALIAS-GAMMA" in c.members
        )
        self.assertEqual(target_cluster.canonical_representative, "SKF-6205-2Z")
        self.assertIn("6205ZZ", target_cluster.members)

    def test_active_sku_resolves_directly_with_zero_hops(self) -> None:
        """Active non-deprecated catalog SKU resolves directly with hop_count=0."""
        res = self.eol.resolve_substitution("SKF-6205-2Z")
        self.assertEqual(res.status, "active_direct")
        self.assertEqual(res.terminal_sku, "SKF-6205-2Z")
        self.assertEqual(res.hop_count, 0)

    def test_unknown_sku_returns_unknown_status_safely(self) -> None:
        """Unknown SKU outside snapshot catalog returns unknown_sku without raising."""
        res = self.eol.resolve_substitution("NON-EXISTENT-PART-404")
        self.assertEqual(res.status, "unknown_sku")
        self.assertIsNone(res.terminal_sku)
        self.assertFalse(res.cycle_detected)


if __name__ == "__main__":
    unittest.main()
