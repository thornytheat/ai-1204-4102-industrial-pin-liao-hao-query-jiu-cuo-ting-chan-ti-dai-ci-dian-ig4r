"""Service facade for Module M5: MRO part-number OCR/typo correction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from b2b_part_normalizer.core.catalog_store import InvalidRequestError, load_mro_rules
from b2b_part_normalizer.sku_code_cleaner.contracts import CleanedCodeResult
from b2b_part_normalizer.typo_corrector.contracts import (
    CorrectionOutcome,
    CorrectorPolicy,
)
from b2b_part_normalizer.typo_corrector.weighted_edit import (
    run_typo_correction,
    weighted_damerau_with_edits,
)


class TypoCorrectorService:
    """Corrects OCR and keyboard typos in buyer MRO part numbers with zero-hit safety."""

    def __init__(self, policy: CorrectorPolicy | None = None, rules_path: Path | None = None) -> None:
        if policy is not None:
            self._policy = policy
        else:
            self._policy = CorrectorPolicy.from_rules_dict(load_mro_rules(rules_path))

    @property
    def policy(self) -> CorrectorPolicy:
        return self._policy

    def correct_code(
        self,
        query_code: str,
        code_to_canonical: dict[str, str],
        *,
        top_k: int = 5,
    ) -> CorrectionOutcome:
        """Find best catalog matches for a raw or cleaned part code."""
        if not isinstance(query_code, str):
            raise InvalidRequestError("query_code must be a string")
        return run_typo_correction(query_code, code_to_canonical, self._policy, top_k=top_k)

    def correct_cleaned_result(
        self,
        cleaned: CleanedCodeResult,
        code_to_canonical: dict[str, str],
        *,
        top_k: int = 5,
    ) -> CorrectionOutcome:
        """Correct the primary code extracted by Module M1, also trying unbranded code token."""
        primary_outcome = self.correct_code(cleaned.compact_code, code_to_canonical, top_k=top_k)
        if primary_outcome.best_candidate is not None and primary_outcome.best_candidate.weighted_distance <= 0.6:
            return primary_outcome

        if cleaned.detected_brand and cleaned.primary_code.startswith(cleaned.detected_brand + "-"):
            unbranded = cleaned.primary_code[len(cleaned.detected_brand) + 1 :]
            alt_outcome = self.correct_code(unbranded, code_to_canonical, top_k=top_k)
            if alt_outcome.best_candidate is not None and (
                primary_outcome.best_candidate is None
                or alt_outcome.best_candidate.weighted_distance < primary_outcome.best_candidate.weighted_distance
            ):
                return alt_outcome
        return primary_outcome

    def explain_distance(self, source_code: str, target_code: str) -> dict[str, Any]:
        """Return weighted edit distance and step-by-step operations between two codes."""
        dist, edits = weighted_damerau_with_edits(
            source_code.strip().upper(),
            target_code.strip().upper(),
            self._policy,
        )
        return {
            "source_code": source_code,
            "target_code": target_code,
            "weighted_distance": round(dist, 4),
            "edits": [e.to_dict() for e in edits],
        }
