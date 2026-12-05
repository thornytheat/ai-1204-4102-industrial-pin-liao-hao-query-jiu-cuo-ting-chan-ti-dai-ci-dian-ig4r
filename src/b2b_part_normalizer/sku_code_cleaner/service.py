"""Service facade for Module M1: SKU code cleaning and offset back-projection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from b2b_part_normalizer.core.catalog_store import InvalidRequestError, load_mro_rules
from b2b_part_normalizer.sku_code_cleaner.contracts import (
    CleanedCodeResult,
    CleanerConfig,
)
from b2b_part_normalizer.sku_code_cleaner.offset_normalizer import (
    canonicalize_code_token,
    map_norm_span_to_raw,
    run_offset_normalization,
)


class SkuCodeCleanerService:
    """Cleans non-standard MRO part queries while preserving character offset provenance."""

    def __init__(self, config: CleanerConfig | None = None, rules_path: Path | None = None) -> None:
        if config is not None:
            self._config = config
        else:
            self._config = CleanerConfig.from_rules_dict(load_mro_rules(rules_path))

    @property
    def config(self) -> CleanerConfig:
        return self._config

    def clean_query(self, raw_query: str) -> CleanedCodeResult:
        """Clean a single buyer MRO query and return code plus character offset map."""
        if not isinstance(raw_query, str):
            raise InvalidRequestError("raw_query must be a string")
        return run_offset_normalization(raw_query, self._config)

    def clean_batch(self, raw_queries: list[str]) -> list[CleanedCodeResult]:
        """Clean a list of buyer queries in deterministic order."""
        if not isinstance(raw_queries, list):
            raise InvalidRequestError("raw_queries must be a list of strings")
        return [self.clean_query(item) for item in raw_queries]

    def project_span_to_raw(
        self,
        result: CleanedCodeResult,
        norm_start: int,
        norm_end: int,
    ) -> tuple[int, int, str]:
        """Map a normalized substring span back to raw slice coordinates and raw text."""
        raw_start, raw_end = map_norm_span_to_raw(result.offset_map, norm_start, norm_end)
        return raw_start, raw_end, result.raw_query[raw_start:raw_end]

    def canonical_compact_key(self, code: str) -> str:
        """Compute canonical compact alphanumeric key for exact/alias lookup."""
        cleaned = self.clean_query(code)
        if cleaned.compact_code:
            return cleaned.compact_code
        fallback = canonicalize_code_token(cleaned.normalized_text)
        return "".join(ch for ch in fallback if ch.isalnum())

    def summarize_diagnostics(self, result: CleanedCodeResult) -> dict[str, Any]:
        """Return compact provenance summary for audit logging or API diagnostics."""
        transform_counts: dict[str, int] = {}
        for span in result.offset_map:
            transform_counts[span.transform] = transform_counts.get(span.transform, 0) + 1
        return {
            "primary_code": result.primary_code,
            "compact_code": result.compact_code,
            "detected_brand": result.detected_brand,
            "stripped_prefix": result.stripped_prefix,
            "segment_count": len(result.segments),
            "transform_counts": transform_counts,
            "warnings": list(result.warnings),
        }
