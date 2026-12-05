"""Service facade for Module M7: audit ledger recording and snapshot rollback reconciliation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from b2b_part_normalizer.alias_snapshot.contracts import (
    SnapshotRollbackReceipt,
    SnapshotSwitchReceipt,
)
from b2b_part_normalizer.catalog_matcher.contracts import NormalizationIntent
from b2b_part_normalizer.norm_ledger.contracts import (
    LedgerQueryRecord,
    LedgerSummary,
    ReconciliationReport,
    SnapshotAuditEvent,
)
from b2b_part_normalizer.norm_ledger.wal_ledger import WalLedgerStore


class NormLedgerService:
    """Records normalized query intents, snapshot transitions, and rollback diffs in SQLite WAL."""

    def __init__(self, db_path: Path) -> None:
        self._store = WalLedgerStore(db_path=db_path)

    def record_intent(self, intent: NormalizationIntent) -> LedgerQueryRecord:
        """Append a single normalized MRO intent to the audit ledger."""
        return self._store.append_intent(intent)

    def record_switch_receipt(self, receipt: SnapshotSwitchReceipt) -> SnapshotAuditEvent:
        """Record an atomic snapshot activation event in the audit log."""
        return self._store.append_snapshot_event(
            event_type="SNAPSHOT_ACTIVATE",
            from_snapshot_id=receipt.from_snapshot_id,
            to_snapshot_id=receipt.to_snapshot_id,
            to_snapshot_hash=receipt.to_hash,
            operator=receipt.operator,
            detail={
                "from_hash": receipt.from_hash,
                "reason": receipt.reason,
                "switched_at": receipt.switched_at,
            },
        )

    def record_rollback_receipt(self, receipt: SnapshotRollbackReceipt) -> SnapshotAuditEvent:
        """Record a snapshot rollback event in the audit log."""
        return self._store.append_snapshot_event(
            event_type="SNAPSHOT_ROLLBACK",
            from_snapshot_id=receipt.rolled_back_from,
            to_snapshot_id=receipt.restored_snapshot_id,
            to_snapshot_hash=receipt.restored_hash,
            operator=receipt.operator,
            detail={
                "reason": receipt.reason,
                "switched_at": receipt.switched_at,
            },
        )

    def list_records(
        self,
        *,
        snapshot_id: str | None = None,
        status: str | None = None,
        buyer_org: str | None = None,
        limit: int = 50,
    ) -> list[LedgerQueryRecord]:
        return self._store.list_records(
            snapshot_id=snapshot_id,
            status=status,
            buyer_org=buyer_org,
            limit=limit,
        )

    def list_snapshot_events(self, limit: int = 50) -> list[SnapshotAuditEvent]:
        return self._store.list_snapshot_events(limit=limit)

    def summarize(self, *, snapshot_id: str | None = None) -> LedgerSummary:
        return self._store.compute_summary(snapshot_id=snapshot_id)

    def reconcile_snapshot_change(
        self,
        *,
        baseline_snapshot_id: str,
        target_snapshot_id: str,
        replay_fn: Callable[[str, str, str], NormalizationIntent],
        limit: int = 100,
    ) -> ReconciliationReport:
        """Compare historical baseline queries against the newly active/rolled-back snapshot."""
        return self._store.run_reconciliation(
            baseline_snapshot_id=baseline_snapshot_id,
            target_snapshot_id=target_snapshot_id,
            replay_fn=replay_fn,
            limit=limit,
        )

    def export_audit_bundle(self, *, limit: int = 50) -> dict[str, Any]:
        """Export summary, recent query records, and snapshot events for API or CLI."""
        return {
            "summary": self.summarize().to_dict(),
            "recent_records": [r.to_dict() for r in self.list_records(limit=limit)],
            "snapshot_events": [e.to_dict() for e in self.list_snapshot_events(limit=limit)],
        }
