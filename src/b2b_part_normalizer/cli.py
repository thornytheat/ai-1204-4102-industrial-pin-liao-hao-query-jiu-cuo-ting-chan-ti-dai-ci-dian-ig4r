"""Structured CLI for B2B MRO part-number normalization, snapshot switchover, and ledger audit."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from b2b_part_normalizer.api import NormalizerRuntime


def _run_demo(runtime: NormalizerRuntime) -> dict[str, Any]:
    """Execute end-to-end normal query normalization, v1->v2 switch, and rollback demo."""
    queries_path = runtime.paths.sample_dir / "mro_normal_queries.json"
    queries = json.loads(queries_path.read_text(encoding="utf-8"))

    v1_results: list[dict[str, Any]] = []
    for item in queries:
        res = runtime.normalize_and_record(
            item["raw_query"],
            query_id=item["query_id"],
            buyer_org=item["buyer_org"],
        )
        v1_results.append(res["intent"])

    # Repeat first query to prove cache hit within v1 epoch
    cache_probe = runtime.normalize_and_record(
        queries[0]["raw_query"],
        query_id="Q-NORM-CACHE-HIT",
        buyer_org=queries[0]["buyer_org"],
    )

    # Switch active snapshot to v2 and re-run EOL query to verify cache invalidation + 2-hop successor
    switch_v2 = runtime.activate_and_audit(
        "mro-dict-2026.06-v2",
        operator="cli-demo",
        reason="upgrade_to_v2_eol_catalog",
        reconcile=True,
    )
    v2_probe = runtime.normalize_and_record(
        queries[1]["raw_query"],
        query_id="Q-NORM-V2-PROBE",
        buyer_org=queries[1]["buyer_org"],
    )

    # Roll back to v1 and inspect reconciliation report
    rollback_v1 = runtime.rollback_and_reconcile(
        target_snapshot_id="mro-dict-2026.01-v1",
        operator="cli-demo",
        reason="verify_rollback_reconciliation",
    )

    return {
        "mode": "demo",
        "v1_normalized_count": len(v1_results),
        "v1_results": v1_results,
        "v1_cache_probe_hit": cache_probe["intent"]["cache_hit"],
        "v2_switch_receipt": switch_v2["receipt"],
        "v2_reconciliation": switch_v2["reconciliation"],
        "v2_probe_intent": v2_probe["intent"],
        "rollback_receipt": rollback_v1["receipt"],
        "rollback_reconciliation": rollback_v1["reconciliation"],
        "ledger_summary": runtime.ledger.summarize().to_dict(),
    }


def _run_degraded(runtime: NormalizerRuntime) -> dict[str, Any]:
    """Execute dirty/degraded queries against v2 snapshot (cyclic EOL, zero-hit, unit conflicts)."""
    runtime.activate_and_audit(
        "mro-dict-2026.06-v2",
        operator="cli-degraded",
        reason="activate_v2_with_cyclic_eol",
        reconcile=False,
    )
    queries_path = runtime.paths.sample_dir / "mro_degraded_queries.json"
    queries = json.loads(queries_path.read_text(encoding="utf-8"))

    results: list[dict[str, Any]] = []
    for item in queries:
        res = runtime.normalize_and_record(
            item["raw_query"],
            query_id=item["query_id"],
            buyer_org=item["buyer_org"],
        )
        results.append(res["intent"])

    graph_health = runtime.eol_service.audit_graph_health()
    return {
        "mode": "degraded",
        "active_snapshot_id": runtime.snapshots.get_active_snapshot().snapshot_id,
        "graph_health": graph_health.to_dict(),
        "degraded_results": results,
        "ledger_summary": runtime.ledger.summarize().to_dict(),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="b2b-part-normalizer",
        description="Industrial MRO part-number normalization, alias snapshot switch, and EOL substitution CLI",
    )
    parser.add_argument("--db-path", default=None, help="Override SQLite WAL database path")
    parser.add_argument("--snapshot-dir", default=None, help="Override snapshot JSON directory")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="Run normal MRO normalization + snapshot switch + rollback demo")
    sub.add_parser("degraded", help="Run dirty/degraded queries (cyclic EOL, zero-hit, conflicting units)")

    norm_cmd = sub.add_parser("normalize", help="Normalize a single buyer part query")
    norm_cmd.add_argument("--query", required=True, help="Raw buyer part-number query text")
    norm_cmd.add_argument("--query-id", default="Q-CLI", help="Query identifier")
    norm_cmd.add_argument("--buyer-org", default="cli-buyer", help="Buyer organization ID")

    switch_cmd = sub.add_parser("snapshot-switch", help="Activate or roll back an alias dictionary snapshot")
    switch_cmd.add_argument("--snapshot-id", default=None, help="Snapshot ID to activate")
    switch_cmd.add_argument("--rollback", action="store_true", help="Roll back to previous snapshot")
    switch_cmd.add_argument("--operator", default="cli-operator", help="Operator identity")
    switch_cmd.add_argument("--reason", default="cli_switch", help="Switchover audit reason")

    ledger_cmd = sub.add_parser("ledger", help="Inspect SQLite WAL audit ledger summary and recent records")
    ledger_cmd.add_argument("--limit", type=int, default=20, help="Maximum records to display")
    ledger_cmd.add_argument("--snapshot-id", default=None, help="Optional snapshot filter")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Use isolated temporary workspace for demo/degraded when caller did not specify --db-path
    if args.command in {"demo", "degraded"} and args.db_path is None and args.snapshot_dir is None:
        with tempfile.TemporaryDirectory(prefix="mro_norm_cli_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            runtime = NormalizerRuntime.create(
                db_path=tmp_root / "mro_norm.db",
                snapshot_dir=tmp_root / "snapshots",
            )
            output = _run_demo(runtime) if args.command == "demo" else _run_degraded(runtime)
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return 0

    runtime = NormalizerRuntime.create(db_path=args.db_path, snapshot_dir=args.snapshot_dir)

    if args.command == "demo":
        output = _run_demo(runtime)
    elif args.command == "degraded":
        output = _run_degraded(runtime)
    elif args.command == "normalize":
        output = runtime.normalize_and_record(
            args.query,
            query_id=args.query_id,
            buyer_org=args.buyer_org,
        )
    elif args.command == "snapshot-switch":
        if args.rollback:
            output = runtime.rollback_and_reconcile(
                target_snapshot_id=args.snapshot_id,
                operator=args.operator,
                reason=args.reason,
            )
        else:
            if not args.snapshot_id:
                parser.error("--snapshot-id is required unless --rollback is set")
            output = runtime.activate_and_audit(
                args.snapshot_id,
                operator=args.operator,
                reason=args.reason,
            )
    elif args.command == "ledger":
        output = {
            "summary": runtime.ledger.summarize(snapshot_id=args.snapshot_id).to_dict(),
            "records": [
                r.to_dict()
                for r in runtime.ledger.list_records(snapshot_id=args.snapshot_id, limit=args.limit)
            ],
            "snapshot_events": [
                e.to_dict() for e in runtime.ledger.list_snapshot_events(limit=args.limit)
            ],
        }
    else:
        parser.error(f"Unsupported command: {args.command}")
        return 2

    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
