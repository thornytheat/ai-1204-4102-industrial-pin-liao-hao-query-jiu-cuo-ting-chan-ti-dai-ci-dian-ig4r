"""SQLite WAL storage, atomic JSON persistence, and domain error hierarchy."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class PartNormalizerError(Exception):
    """Base error for MRO part normalizer operations."""

    status_code: int = 500
    error_code: str = "PART_NORMALIZER_ERROR"

    def __init__(self, message: str, *, status_code: int | None = None, error_code: str | None = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class InvalidRequestError(PartNormalizerError):
    """Raised when an input query, payload, or parameter is malformed."""

    status_code = 400
    error_code = "INVALID_REQUEST"


class SnapshotNotFoundError(PartNormalizerError):
    """Raised when a requested dictionary snapshot does not exist."""

    status_code = 404
    error_code = "SNAPSHOT_NOT_FOUND"


class SnapshotValidationError(PartNormalizerError):
    """Raised when a dictionary snapshot violates structural invariants."""

    status_code = 422
    error_code = "SNAPSHOT_VALIDATION_ERROR"


@dataclass(frozen=True)
class RuntimePaths:
    """Resolved runtime filesystem locations for SQLite, snapshots, and configs."""

    project_root: Path
    db_path: Path
    snapshot_dir: Path
    rules_path: Path
    sample_dir: Path


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS dictionary_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    version_tag TEXT NOT NULL,
    description TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    file_path TEXT NOT NULL,
    part_count INTEGER NOT NULL,
    alias_count INTEGER NOT NULL,
    eol_count INTEGER NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 0,
    published_at TEXT NOT NULL,
    activated_at TEXT
);

CREATE TABLE IF NOT EXISTS catalog_parts (
    snapshot_id TEXT NOT NULL,
    canonical_sku TEXT NOT NULL,
    brand TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    lifecycle_status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 50,
    specs_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, canonical_sku),
    FOREIGN KEY (snapshot_id) REFERENCES dictionary_snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS alias_entries (
    snapshot_id TEXT NOT NULL,
    alias_code TEXT NOT NULL,
    alias_compact TEXT NOT NULL,
    canonical_sku TEXT NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, alias_code),
    FOREIGN KEY (snapshot_id) REFERENCES dictionary_snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_alias_compact
    ON alias_entries(snapshot_id, alias_compact);

CREATE TABLE IF NOT EXISTS eol_links (
    snapshot_id TEXT NOT NULL,
    source_sku TEXT NOT NULL,
    target_sku TEXT NOT NULL,
    reason TEXT NOT NULL,
    compatibility_grade TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, source_sku, target_sku),
    FOREIGN KEY (snapshot_id) REFERENCES dictionary_snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS snapshot_switch_history (
    switch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_snapshot_id TEXT,
    to_snapshot_id TEXT NOT NULL,
    from_hash TEXT,
    to_hash TEXT NOT NULL,
    action_type TEXT NOT NULL,
    operator TEXT NOT NULL,
    reason TEXT NOT NULL,
    switched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS normalization_ledger (
    ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    raw_query TEXT NOT NULL,
    cleaned_code TEXT NOT NULL,
    buyer_org TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    resolved_sku TEXT,
    terminal_sku TEXT,
    substitution_hops INTEGER NOT NULL DEFAULT 0,
    substitution_path_json TEXT NOT NULL,
    status TEXT NOT NULL,
    confidence REAL NOT NULL,
    unit_conflict_count INTEGER NOT NULL DEFAULT 0,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ledger_snapshot
    ON normalization_ledger(snapshot_id, recorded_at);

CREATE TABLE IF NOT EXISTS snapshot_audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    from_snapshot_id TEXT,
    to_snapshot_id TEXT NOT NULL,
    to_snapshot_hash TEXT NOT NULL,
    operator TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    baseline_snapshot_id TEXT NOT NULL,
    target_snapshot_id TEXT NOT NULL,
    total_replayed INTEGER NOT NULL,
    drifted_count INTEGER NOT NULL,
    diff_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def canonical_json_sha256(payload: Any) -> str:
    """Compute a deterministic SHA-256 hex digest for JSON-serializable data."""
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def atomic_write_json(target_path: Path, payload: Any) -> str:
    """Atomically write JSON to disk via temp file + fsync + os.replace, returning SHA-256."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    digest = canonical_json_sha256(payload)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", suffix=".tmp", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return digest


def open_wal_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL journaling and foreign keys."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_catalog_schema(db_path: Path) -> None:
    """Create all catalog, snapshot, and ledger tables if absent."""
    conn = open_wal_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def resolve_runtime_paths(
    db_path: str | Path | None = None,
    snapshot_dir: str | Path | None = None,
    rules_path: str | Path | None = None,
    sample_dir: str | Path | None = None,
) -> RuntimePaths:
    """Resolve runtime paths from explicit arguments, env vars, or package defaults."""
    pkg_dir = Path(__file__).resolve().parent
    project_root = pkg_dir.parent.parent.parent
    resolved_db = Path(db_path or os.environ.get("MRO_DB_PATH") or (Path(tempfile.gettempdir()) / "b2b_part_normalizer.db"))
    resolved_snap = Path(
        snapshot_dir or os.environ.get("MRO_SNAPSHOT_DIR") or (Path(tempfile.gettempdir()) / "b2b_part_snapshots")
    )
    resolved_rules = Path(rules_path or os.environ.get("MRO_RULES_PATH") or (project_root / "configs" / "mro_rules.json"))
    resolved_sample = Path(sample_dir or os.environ.get("MRO_SAMPLE_DIR") or (project_root / "sample_data"))
    return RuntimePaths(
        project_root=project_root,
        db_path=resolved_db,
        snapshot_dir=resolved_snap,
        rules_path=resolved_rules,
        sample_dir=resolved_sample,
    )


def load_mro_rules(rules_path: Path | None = None) -> dict[str, Any]:
    """Load rule configuration JSON, falling back to safe defaults if missing."""
    path = rules_path or resolve_runtime_paths().rules_path
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "cleaner": {
            "strip_prefixes": ["P/N:", "PN:", "MODEL:", "MODEL#", "PART#", "SKU:", "料号:", "型号:"],
            "known_brands": ["SKF", "NSK", "SCHNEIDER", "SMC", "FESTO", "OMRON", "PARKER", "MISUMI"],
            "dash_chars": ["-", "‐", "‑", "‒", "–", "—", "−", "－", "_"],
            "slash_chars": ["/", "／", "\\", "＼"],
        },
        "spec_parser": {
            "source_priority": {
                "explicit_labeled": 100,
                "standard_metric_code": 90,
                "inline_unit_value": 80,
                "imperial_conversion": 70,
                "bare_nominal_hint": 40,
            },
            "tolerance_ratio": 0.05,
            "imperial_inch_to_mm": 25.4,
        },
        "typo_corrector": {
            "max_weighted_distance": 1.65,
            "min_confidence": 0.52,
            "transposition_cost": 0.55,
            "confusion_pairs": [["O", "0", 0.25], ["I", "1", 0.25], ["S", "5", 0.35], ["B", "8", 0.35]],
        },
        "fusion": {
            "rrf_k": 12.0,
            "weight_exact_alias": 0.42,
            "weight_typo": 0.24,
            "weight_spec": 0.22,
            "weight_series": 0.12,
            "spec_conflict_penalty": 0.38,
            "cache_capacity": 256,
        },
    }
