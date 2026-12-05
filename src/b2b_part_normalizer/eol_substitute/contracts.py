"""Public contracts for EOL substitution graphs, cycle diagnostics, and equivalence sets."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SubstitutionHop:
    """Single directed EOL transition hop from deprecated SKU to successor SKU."""

    hop_index: int
    source_sku: str
    target_sku: str
    reason: str
    compatibility_grade: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "hop_index": self.hop_index,
            "source_sku": self.source_sku,
            "target_sku": self.target_sku,
            "reason": self.reason,
            "compatibility_grade": self.compatibility_grade,
        }


@dataclass(frozen=True)
class CycleDiagnostic:
    """Diagnostic record describing a detected cycle in the EOL substitution graph (TRAP-20)."""

    entry_sku: str
    cycle_path: tuple[str, ...]
    severity: str = "ERROR"

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_sku": self.entry_sku,
            "cycle_path": list(self.cycle_path),
            "severity": self.severity,
        }


@dataclass(frozen=True)
class EquivalenceCluster:
    """Order-independent merged equivalence cluster of aliases and canonical SKUs (TRAP-22)."""

    canonical_representative: str
    members: tuple[str, ...]
    active_members: tuple[str, ...]
    cluster_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_representative": self.canonical_representative,
            "members": list(self.members),
            "active_members": list(self.active_members),
            "cluster_size": self.cluster_size,
        }


@dataclass(frozen=True)
class SubstitutionResolution:
    """Outcome of traversing the active snapshot's EOL substitution chain for a SKU."""

    snapshot_id: str
    snapshot_hash: str
    start_sku: str
    terminal_sku: str | None
    status: str
    hop_count: int
    hops: tuple[SubstitutionHop, ...] = field(default_factory=tuple)
    cycle_detected: bool = False
    cycle_diagnostic: CycleDiagnostic | None = None
    alternative_terminals: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "start_sku": self.start_sku,
            "terminal_sku": self.terminal_sku,
            "status": self.status,
            "hop_count": self.hop_count,
            "hops": [h.to_dict() for h in self.hops],
            "cycle_detected": self.cycle_detected,
            "cycle_diagnostic": self.cycle_diagnostic.to_dict() if self.cycle_diagnostic else None,
            "alternative_terminals": list(self.alternative_terminals),
        }


@dataclass(frozen=True)
class EolGraphSummary:
    """Health report of an entire snapshot's EOL substitution and equivalence graph."""

    snapshot_id: str
    snapshot_hash: str
    total_nodes: int
    total_edges: int
    cycle_count: int
    cycles: tuple[CycleDiagnostic, ...]
    cluster_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "total_nodes": self.total_nodes,
            "total_edges": self.total_edges,
            "cycle_count": self.cycle_count,
            "cycles": [c.to_dict() for c in self.cycles],
            "cluster_count": self.cluster_count,
        }
