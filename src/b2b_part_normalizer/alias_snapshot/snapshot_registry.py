"""SQLite WAL + atomic JSON dictionary snapshot persistence and switchover engine."""

from __future__ import annotations

import json
import re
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
from b2b_part_normalizer.core.catalog_store import (
    SnapshotNotFoundError,
    SnapshotValidationError,
    atomic_write_json,
    init_catalog_schema,
    open_wal_connection,
    utc_now_iso,
)


def compact_lookup_key(code: str) -> str:
    """Build deterministic alphanumeric lookup key for alias and SKU indexing."""
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def validate_snapshot_payload(payload: dict[str, Any]) -> tuple[str, str, str, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate structural integrity of an incoming MRO dictionary snapshot payload."""
    if not isinstance(payload, dict):
        raise SnapshotValidationError("Snapshot payload must be a JSON object")
    snapshot_id = str(payload.get("snapshot_id", "")).strip()
    version_tag = str(payload.get("version_tag", "")).strip() or "v1"
    description = str(payload.get("description", "")).strip()
    if not snapshot_id or not re.match(r"^[A-Za-z0-9._-]+$", snapshot_id):
        raise SnapshotValidationError("snapshot_id must match ^[A-Za-z0-9._-]+$")

    parts = payload.get("parts")
    aliases = payload.get("aliases", [])
    eol_links = payload.get("eol_links", [])
    if not isinstance(parts, list) or not parts:
        raise SnapshotValidationError("Snapshot must define a non-empty parts list")
    if not isinstance(aliases, list) or not isinstance(eol_links, list):
        raise SnapshotValidationError("aliases and eol_links must be lists")

    sku_set: set[str] = set()
    for part in parts:
        sku = str(part.get("canonical_sku", "")).strip().upper()
        if not sku:
            raise SnapshotValidationError("Every catalog part requires canonical_sku")
        if sku in sku_set:
            raise SnapshotValidationError(f"Duplicate canonical_sku in snapshot: {sku}")
        sku_set.add(sku)

    for alias in aliases:
        target = str(alias.get("canonical_sku", "")).strip().upper()
        code = str(alias.get("alias_code", "")).strip()
        if not code or target not in sku_set:
            raise SnapshotValidationError(f"Alias {code!r} points to unknown canonical_sku {target!r}")

    for link in eol_links:
        src = str(link.get("source_sku", "")).strip().upper()
        dst = str(link.get("target_sku", "")).strip().upper()
        if src not in sku_set or dst not in sku_set:
            raise SnapshotValidationError(f"EOL link {src!r} -> {dst!r} references missing catalog SKU")

    return snapshot_id, version_tag, description, parts, aliases, eol_links


def _row_to_manifest(row: Any) -> SnapshotManifest:
    return SnapshotManifest(
        snapshot_id=row["snapshot_id"],
        version_tag=row["version_tag"],
        description=row["description"],
        snapshot_hash=row["snapshot_hash"],
        file_path=row["file_path"],
        part_count=int(row["part_count"]),
        alias_count=int(row["alias_count"]),
        eol_count=int(row["eol_count"]),
        is_active=bool(row["is_active"]),
        published_at=row["published_at"],
        activated_at=row["activated_at"],
    )


class SnapshotRegistryStore:
    """Durable SQLite WAL + atomic JSON registry for MRO alias snapshots."""

    def __init__(self, db_path: Path, snapshot_dir: Path) -> None:
        self._db_path = db_path
        self._snapshot_dir = snapshot_dir
        init_catalog_schema(db_path)

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def snapshot_dir(self) -> Path:
        return self._snapshot_dir

    def publish_snapshot(self, payload: dict[str, Any], *, activate: bool = False, operator: str = "system") -> SnapshotManifest:
        """Persist an immutable snapshot JSON artifact and index its rows in SQLite WAL."""
        snapshot_id, version_tag, description, parts, aliases, eol_links = validate_snapshot_payload(payload)
        canonical_payload = {
            "snapshot_id": snapshot_id,
            "version_tag": version_tag,
            "description": description,
            "parts": sorted(parts, key=lambda p: str(p["canonical_sku"]).upper()),
            "aliases": sorted(aliases, key=lambda a: str(a["alias_code"]).upper()),
            "eol_links": sorted(
                eol_links,
                key=lambda e: (str(e["source_sku"]).upper(), str(e["target_sku"]).upper()),
            ),
        }
        snapshot_file = self._snapshot_dir / f"{snapshot_id}.json"
        snapshot_hash = atomic_write_json(snapshot_file, canonical_payload)
        now = utc_now_iso()

        conn = open_wal_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM catalog_parts WHERE snapshot_id = ?", (snapshot_id,))
            conn.execute("DELETE FROM alias_entries WHERE snapshot_id = ?", (snapshot_id,))
            conn.execute("DELETE FROM eol_links WHERE snapshot_id = ?", (snapshot_id,))
            conn.execute(
                """
                INSERT INTO dictionary_snapshots (
                    snapshot_id, version_tag, description, snapshot_hash, file_path,
                    part_count, alias_count, eol_count, is_active, published_at, activated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL)
                ON CONFLICT(snapshot_id) DO UPDATE SET
                    version_tag = excluded.version_tag,
                    description = excluded.description,
                    snapshot_hash = excluded.snapshot_hash,
                    file_path = excluded.file_path,
                    part_count = excluded.part_count,
                    alias_count = excluded.alias_count,
                    eol_count = excluded.eol_count,
                    published_at = excluded.published_at
                """,
                (
                    snapshot_id,
                    version_tag,
                    description,
                    snapshot_hash,
                    str(snapshot_file),
                    len(parts),
                    len(aliases),
                    len(eol_links),
                    now,
                ),
            )
            for part in canonical_payload["parts"]:
                conn.execute(
                    """
                    INSERT INTO catalog_parts (
                        snapshot_id, canonical_sku, brand, category, title,
                        lifecycle_status, priority, specs_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        str(part["canonical_sku"]).strip().upper(),
                        str(part.get("brand", "GENERIC")).strip().upper(),
                        str(part.get("category", "general")).strip(),
                        str(part.get("title", "")).strip(),
                        str(part.get("lifecycle_status", "ACTIVE")).strip().upper(),
                        int(part.get("priority", 50)),
                        json.dumps(part.get("specs", {}), ensure_ascii=False, sort_keys=True),
                    ),
                )
            for alias in canonical_payload["aliases"]:
                alias_code = str(alias["alias_code"]).strip().upper()
                conn.execute(
                    """
                    INSERT INTO alias_entries (
                        snapshot_id, alias_code, alias_compact, canonical_sku, source
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        alias_code,
                        compact_lookup_key(alias_code),
                        str(alias["canonical_sku"]).strip().upper(),
                        str(alias.get("source", "manual")).strip(),
                    ),
                )
            for link in canonical_payload["eol_links"]:
                conn.execute(
                    """
                    INSERT INTO eol_links (
                        snapshot_id, source_sku, target_sku, reason, compatibility_grade
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        str(link["source_sku"]).strip().upper(),
                        str(link["target_sku"]).strip().upper(),
                        str(link.get("reason", "lifecycle_replacement")).strip(),
                        str(link.get("compatibility_grade", "DROP_IN")).strip().upper(),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        if activate:
            self.activate_snapshot(snapshot_id, operator=operator, reason="publish_and_activate")
        return self.get_snapshot(snapshot_id)

    def get_snapshot(self, snapshot_id: str) -> SnapshotManifest:
        conn = open_wal_connection(self._db_path)
        try:
            row = conn.execute(
                "SELECT * FROM dictionary_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
            if row is None:
                raise SnapshotNotFoundError(f"Dictionary snapshot not found: {snapshot_id}")
            return _row_to_manifest(row)
        finally:
            conn.close()

    def get_active_snapshot(self) -> SnapshotManifest:
        conn = open_wal_connection(self._db_path)
        try:
            row = conn.execute(
                "SELECT * FROM dictionary_snapshots WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            if row is None:
                raise SnapshotNotFoundError("No active dictionary snapshot is currently activated")
            return _row_to_manifest(row)
        finally:
            conn.close()

    def list_snapshots(self) -> list[SnapshotManifest]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM dictionary_snapshots ORDER BY published_at ASC, snapshot_id ASC"
            ).fetchall()
            return [_row_to_manifest(r) for r in rows]
        finally:
            conn.close()

    def activate_snapshot(
        self,
        snapshot_id: str,
        *,
        operator: str = "system",
        reason: str = "manual_switch",
        action_type: str = "ACTIVATE",
    ) -> SnapshotSwitchReceipt:
        """Atomically switch the active snapshot in SQLite WAL and update pointer JSON."""
        now = utc_now_iso()
        conn = open_wal_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            target = conn.execute(
                "SELECT * FROM dictionary_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
            if target is None:
                conn.rollback()
                raise SnapshotNotFoundError(f"Cannot activate unknown snapshot: {snapshot_id}")

            current = conn.execute(
                "SELECT * FROM dictionary_snapshots WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            from_id = current["snapshot_id"] if current is not None else None
            from_hash = current["snapshot_hash"] if current is not None else None
            to_hash = target["snapshot_hash"]

            conn.execute("UPDATE dictionary_snapshots SET is_active = 0 WHERE is_active = 1")
            conn.execute(
                "UPDATE dictionary_snapshots SET is_active = 1, activated_at = ? WHERE snapshot_id = ?",
                (now, snapshot_id),
            )
            conn.execute(
                """
                INSERT INTO snapshot_switch_history (
                    from_snapshot_id, to_snapshot_id, from_hash, to_hash,
                    action_type, operator, reason, switched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (from_id, snapshot_id, from_hash, to_hash, action_type, operator, reason, now),
            )
            conn.commit()
        finally:
            conn.close()

        atomic_write_json(
            self._snapshot_dir / "active_pointer.json",
            {
                "active_snapshot_id": snapshot_id,
                "snapshot_hash": to_hash,
                "previous_snapshot_id": from_id,
                "action_type": action_type,
                "operator": operator,
                "switched_at": now,
            },
        )
        return SnapshotSwitchReceipt(
            from_snapshot_id=from_id,
            to_snapshot_id=snapshot_id,
            from_hash=from_hash,
            to_hash=to_hash,
            operator=operator,
            reason=reason,
            switched_at=now,
        )

    def rollback_snapshot(
        self,
        target_snapshot_id: str | None = None,
        *,
        operator: str = "system",
        reason: str = "operator_rollback",
    ) -> SnapshotRollbackReceipt:
        """Roll back to a specified or most-recently superseded dictionary snapshot."""
        active = self.get_active_snapshot()
        resolved_target = target_snapshot_id
        if not resolved_target:
            conn = open_wal_connection(self._db_path)
            try:
                row = conn.execute(
                    """
                    SELECT from_snapshot_id FROM snapshot_switch_history
                    WHERE to_snapshot_id = ? AND from_snapshot_id IS NOT NULL
                    ORDER BY switch_id DESC LIMIT 1
                    """,
                    (active.snapshot_id,),
                ).fetchone()
                if row is None:
                    raise SnapshotNotFoundError("No previous snapshot exists in switch history for rollback")
                resolved_target = str(row["from_snapshot_id"])
            finally:
                conn.close()

        receipt = self.activate_snapshot(
            resolved_target,
            operator=operator,
            reason=reason,
            action_type="ROLLBACK",
        )
        return SnapshotRollbackReceipt(
            rolled_back_from=active.snapshot_id,
            restored_snapshot_id=receipt.to_snapshot_id,
            restored_hash=receipt.to_hash,
            operator=operator,
            reason=reason,
            switched_at=receipt.switched_at,
        )

    def load_parts(self, snapshot_id: str) -> dict[str, CatalogPartRecord]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM catalog_parts WHERE snapshot_id = ? ORDER BY canonical_sku ASC",
                (snapshot_id,),
            ).fetchall()
            result: dict[str, CatalogPartRecord] = {}
            for row in rows:
                sku = row["canonical_sku"]
                result[sku] = CatalogPartRecord(
                    canonical_sku=sku,
                    brand=row["brand"],
                    category=row["category"],
                    title=row["title"],
                    lifecycle_status=row["lifecycle_status"],
                    priority=int(row["priority"]),
                    specs=json.loads(row["specs_json"]),
                )
            return result
        finally:
            conn.close()

    def load_aliases(self, snapshot_id: str) -> list[AliasEntry]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM alias_entries WHERE snapshot_id = ? ORDER BY alias_code ASC",
                (snapshot_id,),
            ).fetchall()
            return [
                AliasEntry(
                    alias_code=row["alias_code"],
                    alias_compact=row["alias_compact"],
                    canonical_sku=row["canonical_sku"],
                    source=row["source"],
                )
                for row in rows
            ]
        finally:
            conn.close()

    def load_eol_links(self, snapshot_id: str) -> list[EolLinkEntry]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM eol_links WHERE snapshot_id = ? ORDER BY source_sku ASC, target_sku ASC",
                (snapshot_id,),
            ).fetchall()
            return [
                EolLinkEntry(
                    source_sku=row["source_sku"],
                    target_sku=row["target_sku"],
                    reason=row["reason"],
                    compatibility_grade=row["compatibility_grade"],
                )
                for row in rows
            ]
        finally:
            conn.close()

    def list_switch_history(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM snapshot_switch_history ORDER BY switch_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
