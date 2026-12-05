"""End-to-end integration tests covering CLI subcommands, pure API router, and live HTTP server."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from b2b_part_normalizer.api import NormalizerRuntime, create_http_server, route_request
from b2b_part_normalizer.cli import main as cli_main


class TestEndToEndNormalizer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_e2e_norm_")
        self.root = Path(self._tmp.name)
        self.runtime = NormalizerRuntime.create(
            db_path=self.root / "e2e.db",
            snapshot_dir=self.root / "snapshots",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_route_request_full_lifecycle_switch_and_rollback(self) -> None:
        """Pure HTTP router handles normalize, snapshot switchover, cache invalidation, rollback, and ledger."""
        code, health = route_request("GET", "/healthz", None, self.runtime)
        self.assertEqual(code, 200)
        self.assertEqual(health["active_snapshot_id"], "mro-dict-2026.01-v1")

        code, routes = route_request("GET", "/routes", None, self.runtime)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(routes["routes"]), 6)

        code, norm_v1 = route_request(
            "POST",
            "/api/normalize",
            {"raw_query": "LC1D2510M5C AC220V 25A", "query_id": "Q-E2E-1"},
            self.runtime,
        )
        self.assertEqual(code, 200)
        self.assertEqual(norm_v1["intent"]["terminal_sku"], "SCHNEIDER-LC1D25M7C")
        self.assertEqual(norm_v1["intent"]["substitution_hops"], 1)

        code, switch_res = route_request(
            "POST",
            "/api/snapshots/activate",
            {"snapshot_id": "mro-dict-2026.06-v2", "operator": "e2e"},
            self.runtime,
        )
        self.assertEqual(code, 200)
        self.assertEqual(switch_res["receipt"]["to_snapshot_id"], "mro-dict-2026.06-v2")
        self.assertEqual(switch_res["reconciliation"]["drifted_count"], 1)

        code, norm_v2 = route_request(
            "POST",
            "/api/normalize",
            {"raw_query": "LC1D2510M5C AC220V 25A", "query_id": "Q-E2E-2"},
            self.runtime,
        )
        self.assertEqual(code, 200)
        self.assertEqual(norm_v2["intent"]["terminal_sku"], "SCHNEIDER-LC1D25M7N")
        self.assertEqual(norm_v2["intent"]["substitution_hops"], 2)
        self.assertFalse(norm_v2["intent"]["cache_hit"])

        code, rb_res = route_request(
            "POST",
            "/api/snapshots/rollback",
            {"operator": "e2e", "reason": "rollback_check"},
            self.runtime,
        )
        self.assertEqual(code, 200)
        self.assertEqual(rb_res["receipt"]["restored_snapshot_id"], "mro-dict-2026.01-v1")
        self.assertEqual(rb_res["reconciliation"]["drifted_count"], 1)

        code, ledger = route_request("GET", "/api/ledger?limit=10", None, self.runtime)
        self.assertEqual(code, 200)
        self.assertEqual(ledger["summary"]["total_records"], 2)

    def test_route_request_error_handling_for_invalid_payload_and_404(self) -> None:
        """Missing fields return 400 and unknown endpoints return 404 JSON errors."""
        code, err_400 = route_request("POST", "/api/normalize", {"raw_query": ""}, self.runtime)
        self.assertEqual(code, 400)
        self.assertEqual(err_400["error"], "INVALID_REQUEST")

        code, err_404 = route_request("GET", "/api/nonexistent", None, self.runtime)
        self.assertEqual(code, 404)
        self.assertEqual(err_404["error"], "NOT_FOUND")

    def test_live_threading_http_server_healthz_and_normalize(self) -> None:
        """Live ThreadingHTTPServer responds to GET /healthz and POST /api/normalize over loopback."""
        server = create_http_server("127.0.0.1", 0, self.runtime)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/normalize",
                data=json.dumps({"raw_query": "料号: ＳＫＦ－６２０５／２Ｚ OD52mm"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["intent"]["terminal_sku"], "SKF-6205-2Z")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_cli_demo_subcommand_outputs_valid_json(self) -> None:
        """CLI demo subcommand exits 0 and emits valid structured JSON covering v1->v2->v1."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["demo"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["mode"], "demo")
        self.assertTrue(payload["v1_cache_probe_hit"])
        self.assertEqual(payload["v2_probe_intent"]["terminal_sku"], "SKF-6205-2RSH-C3")
        self.assertEqual(payload["rollback_receipt"]["restored_snapshot_id"], "mro-dict-2026.01-v1")

    def test_cli_degraded_subcommand_outputs_cycle_and_zero_hit_safely(self) -> None:
        """CLI degraded subcommand exits 0 and reports cycle detection, zero-hit, and unit conflicts."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["degraded"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["mode"], "degraded")
        self.assertEqual(payload["graph_health"]["cycle_count"], 1)
        statuses = {item["query_id"]: item["status"] for item in payload["degraded_results"]}
        self.assertEqual(statuses["Q-DEG-001"], "degraded_cycle_detected")
        self.assertEqual(statuses["Q-DEG-002"], "unmatched_zero_hit")
        self.assertEqual(statuses["Q-DEG-005"], "unmatched_zero_hit")


if __name__ == "__main__":
    unittest.main()
