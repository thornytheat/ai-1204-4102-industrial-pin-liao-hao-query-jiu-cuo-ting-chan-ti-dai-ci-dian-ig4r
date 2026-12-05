"""Service facade for Module M2: MRO specification parsing and compatibility scoring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from b2b_part_normalizer.core.catalog_store import InvalidRequestError, load_mro_rules
from b2b_part_normalizer.sku_code_cleaner.contracts import CleanedCodeResult
from b2b_part_normalizer.spec_unit_parser.contracts import (
    ParsedSpecBundle,
    SpecCompatibilityReport,
    SpecParserConfig,
)
from b2b_part_normalizer.spec_unit_parser.metric_arbitrator import (
    arbitrate_spec_conflicts,
    extract_spec_candidates,
)

HARD_CONFLICT_KEYS = {"voltage_v", "voltage_type", "thread_metric_mm", "thread_inch", "od_mm", "bore_mm"}


class SpecUnitParserService:
    """Parses industrial dimensions and scores compatibility against catalog SKU specs."""

    def __init__(self, config: SpecParserConfig | None = None, rules_path: Path | None = None) -> None:
        if config is not None:
            self._config = config
        else:
            self._config = SpecParserConfig.from_rules_dict(load_mro_rules(rules_path))

    @property
    def config(self) -> SpecParserConfig:
        return self._config

    def parse_text(self, normalized_text: str) -> ParsedSpecBundle:
        """Extract and arbitrate MRO dimensions from normalized query text."""
        if not isinstance(normalized_text, str):
            raise InvalidRequestError("normalized_text must be a string")
        candidates = extract_spec_candidates(normalized_text, self._config)
        return arbitrate_spec_conflicts(normalized_text, candidates, self._config)

    def parse_cleaned_result(self, cleaned: CleanedCodeResult) -> ParsedSpecBundle:
        """Parse specifications directly from a Module M1 CleanedCodeResult."""
        return self.parse_text(cleaned.normalized_text)

    def evaluate_compatibility(
        self,
        bundle: ParsedSpecBundle,
        catalog_specs: dict[str, Any],
    ) -> SpecCompatibilityReport:
        """Score dimensional agreement and flag hard physical mismatches."""
        if not bundle.dimensions or not catalog_specs:
            return SpecCompatibilityReport(
                compatibility_score=0.5,
                matched_keys=(),
                mismatched_keys=(),
                hard_conflict=False,
                details=("no_overlapping_dimensions_to_verify",),
            )

        matched: list[str] = []
        mismatched: list[str] = []
        details: list[str] = []
        hard_conflict = False

        for dim_key, dim in sorted(bundle.dimensions.items()):
            if dim_key not in catalog_specs:
                continue
            target_val = catalog_specs[dim_key]
            q_val = dim.canonical_value
            is_match = False
            if isinstance(q_val, (int, float)) and isinstance(target_val, (int, float)):
                denom = max(abs(float(q_val)), abs(float(target_val)), 1e-9)
                is_match = abs(float(q_val) - float(target_val)) / denom <= self._config.tolerance_ratio
            else:
                is_match = str(q_val).upper() == str(target_val).upper()

            if is_match:
                matched.append(dim_key)
                details.append(f"match:{dim_key}={q_val}")
            else:
                mismatched.append(dim_key)
                details.append(f"mismatch:{dim_key}(query={q_val},catalog={target_val})")
                if dim_key in HARD_CONFLICT_KEYS:
                    hard_conflict = True

        overlap = len(matched) + len(mismatched)
        if overlap == 0:
            score = 0.5
            details.append("no_shared_dimension_keys")
        else:
            raw_ratio = len(matched) / overlap
            score = raw_ratio * (0.35 if hard_conflict else 1.0)

        return SpecCompatibilityReport(
            compatibility_score=score,
            matched_keys=tuple(matched),
            mismatched_keys=tuple(mismatched),
            hard_conflict=hard_conflict,
            details=tuple(details),
        )
