"""Public contracts for normalization audit ledger and rollback reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LedgerQueryRecord:
    """Immutable audit log entry capturing one normalized buyer MRO query."""

    ledger_id: int
    query_id: str
    raw_query: str
    cleaned_code: str
    buyer_org: str
    snapshot_id: str
    snapshot_hash: str
    resolved_sku: str | None
    terminal_sku: str | None
    substitution_hops: int
    substitution_path: tuple[str, ...]
    status: str
    confidence: float
    unit_conflict_count: int
    cache_hit: bool
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger_id": self.ledger_id,
            "query_id": self.query_id,
            "raw_query": self.raw_query,
            "cleaned_code": self.cleaned_code,
            "buyer_org": self.buyer_org,
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "resolved_sku": self.resolved_sku,
            "terminal_sku": self.terminal_sku,
            "substitution_hops": self.substitution_hops,
            "substitution_path": list(self.substitution_path),
            "status": self.status,
            "confidence": round(self.confidence, 4),
            "unit_conflict_count": self.unit_conflict_count,
            "cache_hit": self.cache_hit,
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class SnapshotAuditEvent:
    """Audit event recording a snapshot publication, activation, or rollback."""

    event_id: int
    event_type: str
    from_snapshot_id: str | None
    to_snapshot_id: str
    to_snapshot_hash: str
    operator: str
    detail: dict[str, Any]
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "from_snapshot_id": self.from_snapshot_id,
            "to_snapshot_id": self.to_snapshot_id,
            "to_snapshot_hash": self.to_snapshot_hash,
            "operator": self.operator,
            "detail": dict(self.detail),
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class ReconciliationItem:
    """Single drifted query discovered when reconciling logged intents after snapshot switch/rollback."""

    ledger_id: int
    query_id: str
    raw_query: str
    previous_snapshot_id: str
    current_snapshot_id: str
    previous_terminal_sku: str | None
    current_terminal_sku: str | None
    previous_status: str
    current_status: str
    previous_hops: int
    current_hops: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger_id": self.ledger_id,
            "query_id": self.query_id,
            "raw_query": self.raw_query,
            "previous_snapshot_id": self.previous_snapshot_id,
            "current_snapshot_id": self.current_snapshot_id,
            "previous_terminal_sku": self.previous_terminal_sku,
            "current_terminal_sku": self.current_terminal_sku,
            "previous_status": self.previous_status,
            "current_status": self.current_status,
            "previous_hops": self.previous_hops,
            "current_hops": self.current_hops,
        }


@dataclass(frozen=True)
class ReconciliationReport:
    """Persisted reconciliation diff summary comparing baseline logged queries to current snapshot."""

    run_id: int
    baseline_snapshot_id: str
    target_snapshot_id: str
    total_replayed: int
    drifted_count: int
    drifted_items: tuple[ReconciliationItem, ...] = field(default_factory=tuple)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "baseline_snapshot_id": self.baseline_snapshot_id,
            "target_snapshot_id": self.target_snapshot_id,
            "total_replayed": self.total_replayed,
            "drifted_count": self.drifted_count,
            "drifted_items": [item.to_dict() for item in self.drifted_items],
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class LedgerSummary:
    """Aggregated operational counts across normalization audit ledger rows."""

    total_records: int
    status_breakdown: dict[str, int]
    snapshot_breakdown: dict[str, int]
    total_substituted: int
    total_cycles_detected: int
    total_unit_conflicts: int
    cache_hit_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_records": self.total_records,
            "status_breakdown": dict(self.status_breakdown),
            "snapshot_breakdown": dict(self.snapshot_breakdown),
            "total_substituted": self.total_substituted,
            "total_cycles_detected": self.total_cycles_detected,
            "total_unit_conflicts": self.total_unit_conflicts,
            "cache_hit_count": self.cache_hit_count,
        }
