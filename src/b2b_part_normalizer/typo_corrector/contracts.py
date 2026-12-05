"""Public contracts for OCR/keyboard confusion matrix part-number typo correction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ConfusionRule:
    """Symmetric character confusion penalty (e.g. O <-> 0 costs 0.25 instead of 1.0)."""

    char_a: str
    char_b: str
    cost: float


@dataclass(frozen=True)
class CorrectorPolicy:
    """Thresholds and confusion weights governing candidate recall and acceptance."""

    max_weighted_distance: float = 1.65
    min_confidence: float = 0.52
    transposition_cost: float = 0.55
    confusion_rules: tuple[ConfusionRule, ...] = (
        ConfusionRule("O", "0", 0.25),
        ConfusionRule("I", "1", 0.25),
        ConfusionRule("L", "1", 0.30),
        ConfusionRule("I", "L", 0.30),
        ConfusionRule("S", "5", 0.35),
        ConfusionRule("B", "8", 0.35),
        ConfusionRule("Z", "2", 0.35),
        ConfusionRule("G", "6", 0.40),
        ConfusionRule("Q", "0", 0.40),
        ConfusionRule("D", "0", 0.45),
        ConfusionRule("U", "V", 0.50),
    )

    @classmethod
    def from_rules_dict(cls, rules: dict[str, Any]) -> CorrectorPolicy:
        section = rules.get("typo_corrector", {})
        pairs = section.get("confusion_pairs")
        if pairs:
            parsed_rules = tuple(
                ConfusionRule(str(a).upper(), str(b).upper(), float(c))
                for a, b, c in pairs
            )
        else:
            parsed_rules = cls.confusion_rules
        return cls(
            max_weighted_distance=float(section.get("max_weighted_distance", cls.max_weighted_distance)),
            min_confidence=float(section.get("min_confidence", cls.min_confidence)),
            transposition_cost=float(section.get("transposition_cost", cls.transposition_cost)),
            confusion_rules=parsed_rules,
        )


@dataclass(frozen=True)
class EditOperation:
    """Single edit operation transforming query code into candidate catalog code."""

    op_type: str
    query_pos: int
    source_char: str
    target_char: str
    cost: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "op_type": self.op_type,
            "query_pos": self.query_pos,
            "source_char": self.source_char,
            "target_char": self.target_char,
            "cost": round(self.cost, 4),
        }


@dataclass(frozen=True)
class CorrectionCandidate:
    """Ranked candidate part code produced by weighted Damerau-Levenshtein matching."""

    matched_code: str
    canonical_sku: str
    weighted_distance: float
    confidence: float
    edits: tuple[EditOperation, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "matched_code": self.matched_code,
            "canonical_sku": self.canonical_sku,
            "weighted_distance": round(self.weighted_distance, 4),
            "confidence": round(self.confidence, 4),
            "edits": [e.to_dict() for e in self.edits],
        }


@dataclass(frozen=True)
class CorrectionOutcome:
    """Safe structured result of part-number correction including zero-hit guard (TRAP-43)."""

    query_code: str
    status: str
    best_candidate: CorrectionCandidate | None
    candidates: tuple[CorrectionCandidate, ...] = field(default_factory=tuple)
    evaluated_vocabulary_size: int = 0
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_code": self.query_code,
            "status": self.status,
            "best_candidate": self.best_candidate.to_dict() if self.best_candidate else None,
            "candidates": [c.to_dict() for c in self.candidates],
            "evaluated_vocabulary_size": self.evaluated_vocabulary_size,
            "fallback_reason": self.fallback_reason,
        }
