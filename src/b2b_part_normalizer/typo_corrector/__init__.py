"""Module M5: Weighted Damerau-Levenshtein MRO part-number typo corrector."""

from b2b_part_normalizer.typo_corrector.contracts import (
    ConfusionRule,
    CorrectionCandidate,
    CorrectionOutcome,
    CorrectorPolicy,
    EditOperation,
)
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService

__all__ = [
    "ConfusionRule",
    "CorrectionCandidate",
    "CorrectionOutcome",
    "CorrectorPolicy",
    "EditOperation",
    "TypoCorrectorService",
]
