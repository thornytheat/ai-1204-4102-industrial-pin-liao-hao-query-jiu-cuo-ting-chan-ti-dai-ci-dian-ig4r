"""SQLite WAL audit ledger store and rollback reconciliation engine."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from b2b_part_normalizer.catalog_matcher.contracts import NormalizationIntent
from b2b_part_normalizer.core.catalog_store import (
    init_catalog_schema,
    open_wal_connection,
    utc_now_iso,
)
from b2b_part_normalizer.norm_ledger.contracts import (
    LedgerQueryRecord,
    LedgerSummary,
    ReconciliationItem,
    ReconciliationReport,
    SnapshotAuditEvent,
)


def _row_to_ledger_record(row: Any) -> LedgerQueryRecord:
    return LedgerQueryRecord(
        ledger_id=int(row["ledger_id"]),
        query_id=row["query_id"],
        raw_query=row["raw_query"],
        cleaned_code=row["cleaned_code"],
        buyer_org=row["buyer_org"],
        snapshot_id=row["snapshot_id"],
        snapshot_hash=row["snapshot_hash"],
        resolved_sku=row["resolved_sku"],
        terminal_sku=row["terminal_sku"],
        substitution_hops=int(row["substitution_hops"]),
        substitution_path=tuple(json.loads(row["substitution_path_json"])),
        status=row["status"],
        confidence=float(row["confidence"]),
        unit_conflict_count=int(row["unit_conflict_count"]),
        cache_hit=bool(row["cache_hit"]),
        recorded_at=row["recorded_at"],
    )


def _row_to_audit_event(row: Any) -> SnapshotAuditEvent:
    return SnapshotAuditEvent(
        event_id=int(row["event_id"]),
        event_type=row["event_type"],
        from_snapshot_id=row["from_snapshot_id"],
        to_snapshot_id=row["to_snapshot_id"],
        to_snapshot_hash=row["to_snapshot_hash"],
        operator=row["operator"],
        detail=json.loads(row["detail_json"]),
        recorded_at=row["recorded_at"],
    )


class WalLedgerStore:
    """Append-only SQLite WAL audit ledger for normalization intents and reconciliation."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        init_catalog_schema(db_path)

    def append_intent(self, intent: NormalizationIntent) -> LedgerQueryRecord:
        now = utc_now_iso()
        conn = open_wal_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                INSERT INTO normalization_ledger (
                    query_id, raw_query, cleaned_code, buyer_org,
                    snapshot_id, snapshot_hash, resolved_sku, terminal_sku,
                    substitution_hops, substitution_path_json, status,
                    confidence, unit_conflict_count, cache_hit, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    intent.query_id,
                    intent.raw_query,
                    intent.cleaned_code,
                    intent.buyer_org,
                    intent.snapshot_id,
                    intent.snapshot_hash,
                    intent.resolved_sku,
                    intent.terminal_sku,
                    intent.substitution_hops,
                    json.dumps(list(intent.substitution_path), ensure_ascii=False),
                    intent.status,
                    float(intent.confidence),
                    len(intent.unit_conflicts),
                    1 if intent.cache_hit else 0,
                    now,
                ),
            )
            ledger_id = int(cur.lastrowid)
            conn.commit()
            row = conn.execute(
                "SELECT * FROM normalization_ledger WHERE ledger_id = ?",
                (ledger_id,),
            ).fetchone()
            return _row_to_ledger_record(row)
        finally:
            conn.close()

    def append_snapshot_event(
        self,
        *,
        event_type: str,
        from_snapshot_id: str | None,
        to_snapshot_id: str,
        to_snapshot_hash: str,
        operator: str,
        detail: dict[str, Any],
    ) -> SnapshotAuditEvent:
        now = utc_now_iso()
        conn = open_wal_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                INSERT INTO snapshot_audit_events (
                    event_type, from_snapshot_id, to_snapshot_id,
                    to_snapshot_hash, operator, detail_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_type,
                    from_snapshot_id,
                    to_snapshot_id,
                    to_snapshot_hash,
                    operator,
                    json.dumps(detail, ensure_ascii=False, sort_keys=True),
                    now,
                ),
            )
            event_id = int(cur.lastrowid)
            conn.commit()
            row = conn.execute(
                "SELECT * FROM snapshot_audit_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            return _row_to_audit_event(row)
        finally:
            conn.close()

    def list_records(
        self,
        *,
        snapshot_id: str | None = None,
        status: str | None = None,
        buyer_org: str | None = None,
        limit: int = 50,
    ) -> list[LedgerQueryRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if snapshot_id:
            clauses.append("snapshot_id = ?")
            params.append(snapshot_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if buyer_org:
            clauses.append("buyer_org = ?")
            params.append(buyer_org)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM normalization_ledger {where_sql} ORDER BY ledger_id DESC LIMIT ?"
        params.append(max(1, int(limit)))

        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [_row_to_ledger_record(r) for r in rows]
        finally:
            conn.close()

    def list_snapshot_events(self, limit: int = 50) -> list[SnapshotAuditEvent]:
        conn = open_wal_connection(self._db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM snapshot_audit_events ORDER BY event_id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [_row_to_audit_event(r) for r in rows]
        finally:
            conn.close()

    def compute_summary(self, *, snapshot_id: str | None = None) -> LedgerSummary:
        conn = open_wal_connection(self._db_path)
        try:
            where = "WHERE snapshot_id = ?" if snapshot_id else ""
            params = (snapshot_id,) if snapshot_id else ()
            rows = conn.execute(f"SELECT * FROM normalization_ledger {where}", params).fetchall()
            status_counts: dict[str, int] = {}
            snap_counts: dict[str, int] = {}
            total_sub = 0
            total_cycles = 0
            total_conflicts = 0
            cache_hits = 0
            for row in rows:
                st = row["status"]
                sid = row["snapshot_id"]
                status_counts[st] = status_counts.get(st, 0) + 1
                snap_counts[sid] = snap_counts.get(sid, 0) + 1
                if int(row["substitution_hops"]) > 0:
                    total_sub += 1
                if st == "degraded_cycle_detected":
                    total_cycles += 1
                total_conflicts += int(row["unit_conflict_count"])
                if int(row["cache_hit"]) == 1:
                    cache_hits += 1
            return LedgerSummary(
                total_records=len(rows),
                status_breakdown=status_counts,
                snapshot_breakdown=snap_counts,
                total_substituted=total_sub,
                total_cycles_detected=total_cycles,
                total_unit_conflicts=total_conflicts,
                cache_hit_count=cache_hits,
            )
        finally:
            conn.close()

    def run_reconciliation(
        self,
        *,
        baseline_snapshot_id: str,
        target_snapshot_id: str,
        replay_fn: Callable[[str, str, str], NormalizationIntent],
        limit: int = 100,
    ) -> ReconciliationReport:
        """Replay historical ledger queries from baseline snapshot under current snapshot and persist diff."""
        records = list(reversed(self.list_records(snapshot_id=baseline_snapshot_id, limit=limit)))
        drifted: list[ReconciliationItem] = []

        for rec in records:
            replayed = replay_fn(rec.raw_query, rec.query_id, rec.buyer_org)
            if (
                replayed.terminal_sku != rec.terminal_sku
                or replayed.status != rec.status
                or replayed.substitution_hops != rec.substitution_hops
            ):
                drifted.append(
                    ReconciliationItem(
                        ledger_id=rec.ledger_id,
                        query_id=rec.query_id,
                        raw_query=rec.raw_query,
                        previous_snapshot_id=rec.snapshot_id,
                        current_snapshot_id=replayed.snapshot_id,
                        previous_terminal_sku=rec.terminal_sku,
                        current_terminal_sku=replayed.terminal_sku,
                        previous_status=rec.status,
                        current_status=replayed.status,
                        previous_hops=rec.substitution_hops,
                        current_hops=replayed.substitution_hops,
                    )
                )

        now = utc_now_iso()
        conn = open_wal_connection(self._db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                INSERT INTO reconciliation_runs (
                    baseline_snapshot_id, target_snapshot_id,
                    total_replayed, drifted_count, diff_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    baseline_snapshot_id,
                    target_snapshot_id,
                    len(records),
                    len(drifted),
                    json.dumps([d.to_dict() for d in drifted], ensure_ascii=False),
                    now,
                ),
            )
            run_id = int(cur.lastrowid)
            conn.commit()
        finally:
            conn.close()

        return ReconciliationReport(
            run_id=run_id,
            baseline_snapshot_id=baseline_snapshot_id,
            target_snapshot_id=target_snapshot_id,
            total_replayed=len(records),
            drifted_count=len(drifted),
            drifted_items=tuple(drifted),
            created_at=now,
        )
