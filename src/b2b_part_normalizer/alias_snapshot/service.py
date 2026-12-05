"""Service facade for Module M3: versioned alias dictionary snapshot management."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from b2b_part_normalizer.alias_snapshot.contracts import (
    AliasEntry,
    CatalogPartRecord,
    EolLinkEntry,
    SnapshotManifest,
    SnapshotRollbackReceipt,
    SnapshotSwitchReceipt,
)
from b2b_part_normalizer.alias_snapshot.snapshot_registry import (
    SnapshotRegistryStore,
    compact_lookup_key,
)
from b2b_part_normalizer.core.catalog_store import InvalidRequestError


class AliasSnapshotService:
    """Manages immutable MRO alias snapshots, atomic activation, and version rollback."""

    def __init__(self, db_path: Path, snapshot_dir: Path) -> None:
        self._store = SnapshotRegistryStore(db_path=db_path, snapshot_dir=snapshot_dir)

    @property
    def db_path(self) -> Path:
        return self._store.db_path

    @property
    def snapshot_dir(self) -> Path:
        return self._store.snapshot_dir

    def publish_snapshot(
        self,
        payload: dict[str, Any],
        *,
        activate: bool = False,
        operator: str = "system",
    ) -> SnapshotManifest:
        """Validate, persist atomically, and index a dictionary snapshot."""
        return self._store.publish_snapshot(payload, activate=activate, operator=operator)

    def publish_snapshot_file(
        self,
        json_path: Path,
        *,
        activate: bool = False,
        operator: str = "system",
    ) -> SnapshotManifest:
        """Load a snapshot JSON file from disk and publish it into the registry."""
        if not json_path.is_file():
            raise InvalidRequestError(f"Snapshot JSON file not found: {json_path}")
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        return self.publish_snapshot(payload, activate=activate, operator=operator)

    def activate_snapshot(
        self,
        snapshot_id: str,
        *,
        operator: str = "system",
        reason: str = "manual_switch",
    ) -> SnapshotSwitchReceipt:
        """Atomically activate an existing snapshot version."""
        return self._store.activate_snapshot(snapshot_id, operator=operator, reason=reason)

    def rollback_snapshot(
        self,
        target_snapshot_id: str | None = None,
        *,
        operator: str = "system",
        reason: str = "operator_rollback",
    ) -> SnapshotRollbackReceipt:
        """Roll back to a prior dictionary snapshot."""
        return self._store.rollback_snapshot(
            target_snapshot_id=target_snapshot_id,
            operator=operator,
            reason=reason,
        )

    def get_active_snapshot(self) -> SnapshotManifest:
        """Return manifest and SHA-256 digest of the currently active snapshot."""
        return self._store.get_active_snapshot()

    def get_snapshot(self, snapshot_id: str) -> SnapshotManifest:
        return self._store.get_snapshot(snapshot_id)

    def list_snapshots(self) -> list[SnapshotManifest]:
        return self._store.list_snapshots()

    def get_parts_map(self, snapshot_id: str | None = None) -> dict[str, CatalogPartRecord]:
        resolved = snapshot_id or self.get_active_snapshot().snapshot_id
        return self._store.load_parts(resolved)

    def get_aliases(self, snapshot_id: str | None = None) -> list[AliasEntry]:
        resolved = snapshot_id or self.get_active_snapshot().snapshot_id
        return self._store.load_aliases(resolved)

    def get_alias_lookup(self, snapshot_id: str | None = None) -> dict[str, str]:
        """Build compact-key -> canonical_sku lookup covering both aliases and canonical SKUs."""
        resolved = snapshot_id or self.get_active_snapshot().snapshot_id
        lookup: dict[str, str] = {}
        for sku in self._store.load_parts(resolved):
            lookup[compact_lookup_key(sku)] = sku
        for entry in self._store.load_aliases(resolved):
            lookup[entry.alias_compact] = entry.canonical_sku
        return lookup

    def resolve_direct_alias(self, raw_or_cleaned_code: str, snapshot_id: str | None = None) -> str | None:
        """Resolve an exact canonical SKU or alias compact code against a snapshot."""
        key = compact_lookup_key(raw_or_cleaned_code)
        if not key:
            return None
        return self.get_alias_lookup(snapshot_id).get(key)

    def get_eol_links(self, snapshot_id: str | None = None) -> list[EolLinkEntry]:
        resolved = snapshot_id or self.get_active_snapshot().snapshot_id
        return self._store.load_eol_links(resolved)

    def get_switch_history(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._store.list_switch_history(limit=limit)
