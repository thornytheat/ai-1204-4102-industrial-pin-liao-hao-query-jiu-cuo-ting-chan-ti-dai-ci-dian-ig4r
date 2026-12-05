"""Module M3: SQLite WAL + atomic JSON alias dictionary snapshot registry."""

from b2b_part_normalizer.alias_snapshot.contracts import (
    AliasEntry,
    CatalogPartRecord,
    EolLinkEntry,
    SnapshotManifest,
    SnapshotRollbackReceipt,
    SnapshotSwitchReceipt,
)
from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService

__all__ = [
    "AliasEntry",
    "AliasSnapshotService",
    "CatalogPartRecord",
    "EolLinkEntry",
    "SnapshotManifest",
    "SnapshotRollbackReceipt",
    "SnapshotSwitchReceipt",
]
