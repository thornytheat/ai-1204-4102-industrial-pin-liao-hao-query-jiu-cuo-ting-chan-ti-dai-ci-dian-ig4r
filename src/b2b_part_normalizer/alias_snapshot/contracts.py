"""Public contracts for immutable MRO alias dictionary snapshots and switchover."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CatalogPartRecord:
    """Canonical industrial MRO catalog part stored in a dictionary snapshot."""

    canonical_sku: str
    brand: str
    category: str
    title: str
    lifecycle_status: str
    priority: int = 50
    specs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_sku": self.canonical_sku,
            "brand": self.brand,
            "category": self.category,
            "title": self.title,
            "lifecycle_status": self.lifecycle_status,
            "priority": self.priority,
            "specs": dict(self.specs),
        }


@dataclass(frozen=True)
class AliasEntry:
    """Non-standard buyer/vendor part-number alias mapping to a canonical SKU."""

    alias_code: str
    alias_compact: str
    canonical_sku: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias_code": self.alias_code,
            "alias_compact": self.alias_compact,
            "canonical_sku": self.canonical_sku,
            "source": self.source,
        }


@dataclass(frozen=True)
class EolLinkEntry:
    """Directed end-of-life substitution link from a deprecated SKU to a successor."""

    source_sku: str
    target_sku: str
    reason: str
    compatibility_grade: str = "DROP_IN"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_sku": self.source_sku,
            "target_sku": self.target_sku,
            "reason": self.reason,
            "compatibility_grade": self.compatibility_grade,
        }


@dataclass(frozen=True)
class SnapshotManifest:
    """Metadata and integrity digest for a versioned MRO dictionary snapshot."""

    snapshot_id: str
    version_tag: str
    description: str
    snapshot_hash: str
    file_path: str
    part_count: int
    alias_count: int
    eol_count: int
    is_active: bool
    published_at: str
    activated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "version_tag": self.version_tag,
            "description": self.description,
            "snapshot_hash": self.snapshot_hash,
            "file_path": self.file_path,
            "part_count": self.part_count,
            "alias_count": self.alias_count,
            "eol_count": self.eol_count,
            "is_active": self.is_active,
            "published_at": self.published_at,
            "activated_at": self.activated_at,
        }


@dataclass(frozen=True)
class SnapshotSwitchReceipt:
    """Receipt returned after an atomic snapshot activation switchover."""

    from_snapshot_id: str | None
    to_snapshot_id: str
    from_hash: str | None
    to_hash: str
    operator: str
    reason: str
    switched_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_snapshot_id": self.from_snapshot_id,
            "to_snapshot_id": self.to_snapshot_id,
            "from_hash": self.from_hash,
            "to_hash": self.to_hash,
            "operator": self.operator,
            "reason": self.reason,
            "switched_at": self.switched_at,
        }


@dataclass(frozen=True)
class SnapshotRollbackReceipt:
    """Receipt returned after rolling back to a prior dictionary snapshot."""

    rolled_back_from: str
    restored_snapshot_id: str
    restored_hash: str
    operator: str
    reason: str
    switched_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rolled_back_from": self.rolled_back_from,
            "restored_snapshot_id": self.restored_snapshot_id,
            "restored_hash": self.restored_hash,
            "operator": self.operator,
            "reason": self.reason,
            "switched_at": self.switched_at,
        }
