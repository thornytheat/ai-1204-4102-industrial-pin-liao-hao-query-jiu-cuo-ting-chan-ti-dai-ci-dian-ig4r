"""HTTP JSON API server and pure request router for B2B MRO Part Normalizer."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.catalog_matcher.service import CatalogMatcherService
from b2b_part_normalizer.core.catalog_store import (
    InvalidRequestError,
    PartNormalizerError,
    RuntimePaths,
    SnapshotNotFoundError,
    resolve_runtime_paths,
)
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService
from b2b_part_normalizer.norm_ledger.service import NormLedgerService
from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService

ROUTE_TABLE = [
    {"method": "GET", "path": "/healthz", "description": "Service liveness and active snapshot hash"},
    {"method": "GET", "path": "/routes", "description": "List available HTTP JSON endpoints"},
    {"method": "POST", "path": "/api/normalize", "description": "Normalize buyer MRO query and resolve EOL substitute"},
    {"method": "POST", "path": "/api/snapshots/activate", "description": "Atomically activate a published alias snapshot"},
    {"method": "POST", "path": "/api/snapshots/rollback", "description": "Roll back active snapshot and run ledger reconciliation"},
    {"method": "GET", "path": "/api/ledger", "description": "Inspect normalization audit ledger and snapshot switch events"},
]


@dataclass
class NormalizerRuntime:
    """Assembled runtime container connecting all seven business modules."""

    paths: RuntimePaths
    cleaner: SkuCodeCleanerService
    spec_parser: SpecUnitParserService
    snapshots: AliasSnapshotService
    eol_service: EolSubstituteService
    typo_corrector: TypoCorrectorService
    matcher: CatalogMatcherService
    ledger: NormLedgerService

    @classmethod
    def create(
        cls,
        *,
        db_path: str | Path | None = None,
        snapshot_dir: str | Path | None = None,
        rules_path: str | Path | None = None,
        sample_dir: str | Path | None = None,
        bootstrap_samples: bool = True,
    ) -> NormalizerRuntime:
        paths = resolve_runtime_paths(
            db_path=db_path,
            snapshot_dir=snapshot_dir,
            rules_path=rules_path,
            sample_dir=sample_dir,
        )
        cleaner = SkuCodeCleanerService(rules_path=paths.rules_path)
        spec_parser = SpecUnitParserService(rules_path=paths.rules_path)
        snapshots = AliasSnapshotService(db_path=paths.db_path, snapshot_dir=paths.snapshot_dir)
        eol_service = EolSubstituteService(snapshot_service=snapshots)
        typo_corrector = TypoCorrectorService(rules_path=paths.rules_path)
        matcher = CatalogMatcherService(
            cleaner=cleaner,
            spec_parser=spec_parser,
            snapshots=snapshots,
            eol_service=eol_service,
            typo_corrector=typo_corrector,
            rules_path=paths.rules_path,
        )
        ledger = NormLedgerService(db_path=paths.db_path)
        runtime = cls(
            paths=paths,
            cleaner=cleaner,
            spec_parser=spec_parser,
            snapshots=snapshots,
            eol_service=eol_service,
            typo_corrector=typo_corrector,
            matcher=matcher,
            ledger=ledger,
        )
        if bootstrap_samples:
            runtime.ensure_bootstrap_snapshots()
        return runtime

    def ensure_bootstrap_snapshots(self) -> None:
        """Publish bundled sample snapshots v1 and v2 and activate v1 if no snapshot is active."""
        existing = {snap.snapshot_id for snap in self.snapshots.list_snapshots()}
        v1_path = self.paths.sample_dir / "snapshot_v1.json"
        v2_path = self.paths.sample_dir / "snapshot_v2.json"
        if v1_path.is_file() and "mro-dict-2026.01-v1" not in existing:
            self.snapshots.publish_snapshot_file(v1_path, activate=False, operator="bootstrap")
        if v2_path.is_file() and "mro-dict-2026.06-v2" not in existing:
            self.snapshots.publish_snapshot_file(v2_path, activate=False, operator="bootstrap")
        try:
            self.snapshots.get_active_snapshot()
        except SnapshotNotFoundError:
            snaps = self.snapshots.list_snapshots()
            if snaps:
                receipt = self.snapshots.activate_snapshot(
                    snaps[0].snapshot_id,
                    operator="bootstrap",
                    reason="initial_activation",
                )
                self.ledger.record_switch_receipt(receipt)

    def normalize_and_record(
        self,
        raw_query: str,
        *,
        query_id: str = "Q-ADHOC",
        buyer_org: str = "default-org",
        top_k: int = 5,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Run normalization pipeline and persist the audit record into SQLite WAL ledger."""
        intent = self.matcher.normalize_query(
            raw_query,
            query_id=query_id,
            buyer_org=buyer_org,
            top_k=top_k,
            use_cache=use_cache,
        )
        record = self.ledger.record_intent(intent)
        return {
            "intent": intent.to_dict(),
            "ledger_id": record.ledger_id,
            "cache_stats": self.matcher.cache_stats.to_dict(),
        }

    def activate_and_audit(
        self,
        snapshot_id: str,
        *,
        operator: str = "api-operator",
        reason: str = "snapshot_switch",
        reconcile: bool = True,
    ) -> dict[str, Any]:
        """Activate a snapshot, write audit event, and optionally reconcile prior queries."""
        receipt = self.snapshots.activate_snapshot(snapshot_id, operator=operator, reason=reason)
        audit_event = self.ledger.record_switch_receipt(receipt)
        reconciliation = None
        if reconcile and receipt.from_snapshot_id and receipt.from_snapshot_id != receipt.to_snapshot_id:
            reconciliation = self.ledger.reconcile_snapshot_change(
                baseline_snapshot_id=receipt.from_snapshot_id,
                target_snapshot_id=receipt.to_snapshot_id,
                replay_fn=lambda q, qid, org: self.matcher.normalize_query(
                    q, query_id=qid, buyer_org=org, use_cache=False
                ),
            ).to_dict()
        return {
            "receipt": receipt.to_dict(),
            "audit_event": audit_event.to_dict(),
            "reconciliation": reconciliation,
            "cache_stats": self.matcher.cache_stats.to_dict(),
        }

    def rollback_and_reconcile(
        self,
        target_snapshot_id: str | None = None,
        *,
        operator: str = "api-operator",
        reason: str = "snapshot_rollback",
    ) -> dict[str, Any]:
        """Roll back active snapshot, write audit event, and compute rollback reconciliation diff."""
        receipt = self.snapshots.rollback_snapshot(
            target_snapshot_id=target_snapshot_id,
            operator=operator,
            reason=reason,
        )
        audit_event = self.ledger.record_rollback_receipt(receipt)
        reconciliation = self.ledger.reconcile_snapshot_change(
            baseline_snapshot_id=receipt.rolled_back_from,
            target_snapshot_id=receipt.restored_snapshot_id,
            replay_fn=lambda q, qid, org: self.matcher.normalize_query(
                q, query_id=qid, buyer_org=org, use_cache=False
            ),
        )
        return {
            "receipt": receipt.to_dict(),
            "audit_event": audit_event.to_dict(),
            "reconciliation": reconciliation.to_dict(),
            "cache_stats": self.matcher.cache_stats.to_dict(),
        }


def route_request(
    method: str,
    raw_path: str,
    body: dict[str, Any] | None,
    runtime: NormalizerRuntime,
) -> tuple[int, dict[str, Any]]:
    """Pure HTTP router returning (status_code, json_dict) for easy unit and server execution."""
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/") or "/"
    query = parse_qs(parsed.query)
    verb = method.upper()
    payload = body if isinstance(body, dict) else {}

    try:
        if verb == "GET" and path == "/healthz":
            active = runtime.snapshots.get_active_snapshot()
            return 200, {
                "status": "ok",
                "service": "b2b_part_normalizer",
                "active_snapshot_id": active.snapshot_id,
                "active_snapshot_hash": active.snapshot_hash,
                "cache_stats": runtime.matcher.cache_stats.to_dict(),
            }

        if verb == "GET" and path == "/routes":
            return 200, {
                "service": "b2b_part_normalizer",
                "routes": ROUTE_TABLE,
                "snapshots": [s.to_dict() for s in runtime.snapshots.list_snapshots()],
            }

        if verb == "POST" and path == "/api/normalize":
            raw_query = payload.get("raw_query")
            if not isinstance(raw_query, str) or not raw_query.strip():
                raise InvalidRequestError("Field 'raw_query' must be a non-empty string")
            query_id = str(payload.get("query_id") or "Q-API")
            buyer_org = str(payload.get("buyer_org") or "api-buyer")
            top_k = int(payload.get("top_k", 5))
            use_cache = bool(payload.get("use_cache", True))
            return 200, runtime.normalize_and_record(
                raw_query,
                query_id=query_id,
                buyer_org=buyer_org,
                top_k=top_k,
                use_cache=use_cache,
            )

        if verb == "POST" and path == "/api/snapshots/activate":
            snapshot_id = str(payload.get("snapshot_id") or "").strip()
            if not snapshot_id:
                raise InvalidRequestError("Field 'snapshot_id' is required")
            operator = str(payload.get("operator") or "api-operator")
            reason = str(payload.get("reason") or "api_activate")
            reconcile = bool(payload.get("reconcile", True))
            return 200, runtime.activate_and_audit(
                snapshot_id,
                operator=operator,
                reason=reason,
                reconcile=reconcile,
            )

        if verb == "POST" and path == "/api/snapshots/rollback":
            target_id = payload.get("target_snapshot_id")
            if target_id is not None:
                target_id = str(target_id).strip() or None
            operator = str(payload.get("operator") or "api-operator")
            reason = str(payload.get("reason") or "api_rollback")
            return 200, runtime.rollback_and_reconcile(
                target_snapshot_id=target_id,
                operator=operator,
                reason=reason,
            )

        if verb == "GET" and path == "/api/ledger":
            limit = int(query.get("limit", ["50"])[0])
            snapshot_filter = query.get("snapshot_id", [None])[0]
            status_filter = query.get("status", [None])[0]
            records = runtime.ledger.list_records(
                snapshot_id=snapshot_filter,
                status=status_filter,
                limit=limit,
            )
            return 200, {
                "summary": runtime.ledger.summarize(snapshot_id=snapshot_filter).to_dict(),
                "records": [r.to_dict() for r in records],
                "snapshot_events": [e.to_dict() for e in runtime.ledger.list_snapshot_events(limit=limit)],
            }

        return 404, {"error": "NOT_FOUND", "message": f"No route registered for {verb} {path}"}
    except PartNormalizerError as exc:
        return exc.status_code, {"error": exc.error_code, "message": str(exc)}
    except (ValueError, TypeError) as exc:
        return 400, {"error": "INVALID_REQUEST", "message": str(exc)}


def create_http_server(host: str, port: int, runtime: NormalizerRuntime) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to the given runtime."""

    class NormalizerRequestHandler(BaseHTTPRequestHandler):
        def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _read_json_body(self) -> tuple[dict[str, Any] | None, str | None]:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return {}, None
            try:
                length = int(raw_len)
            except ValueError:
                return None, "Invalid Content-Length header"
            raw = self.rfile.read(max(0, length))
            if not raw:
                return {}, None
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return None, f"Malformed JSON payload: {exc}"
            if not isinstance(parsed, dict):
                return None, "JSON request body must be an object"
            return parsed, None

        def do_GET(self) -> None:
            status, payload = route_request("GET", self.path, None, runtime)
            self._send_json(status, payload)

        def do_POST(self) -> None:
            body, err = self._read_json_body()
            if err is not None:
                self._send_json(400, {"error": "INVALID_JSON", "message": err})
                return
            status, payload = route_request("POST", self.path, body, runtime)
            self._send_json(status, payload)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ThreadingHTTPServer((host, port), NormalizerRequestHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run B2B MRO Part Normalizer HTTP API server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host address")
    parser.add_argument("--port", type=int, default=8000, help="Bind TCP port")
    parser.add_argument("--db-path", default=None, help="SQLite WAL database path")
    parser.add_argument("--snapshot-dir", default=None, help="Snapshot JSON directory")
    args = parser.parse_args(argv)

    runtime = NormalizerRuntime.create(db_path=args.db_path, snapshot_dir=args.snapshot_dir)
    server = create_http_server(args.host, args.port, runtime)
    print(
        json.dumps(
            {
                "event": "server_started",
                "host": args.host,
                "port": server.server_port,
                "active_snapshot": runtime.snapshots.get_active_snapshot().snapshot_id,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
