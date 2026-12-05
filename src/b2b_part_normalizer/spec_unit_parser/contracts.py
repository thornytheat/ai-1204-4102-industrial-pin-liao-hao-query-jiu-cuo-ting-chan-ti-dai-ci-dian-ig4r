"""Public contracts for MRO dimensional specifications and conflict arbitration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SpecParserConfig:
    """Priority weights and conversion constants for specification arbitration."""

    source_priority: dict[str, int] = field(
        default_factory=lambda: {
            "explicit_labeled": 100,
            "standard_metric_code": 90,
            "inline_unit_value": 80,
            "imperial_conversion": 70,
            "bare_nominal_hint": 40,
        }
    )
    tolerance_ratio: float = 0.05
    imperial_inch_to_mm: float = 25.4

    @classmethod
    def from_rules_dict(cls, rules: dict[str, Any]) -> SpecParserConfig:
        section = rules.get("spec_parser", {})
        default = cls()
        return cls(
            source_priority=dict(section.get("source_priority", default.source_priority)),
            tolerance_ratio=float(section.get("tolerance_ratio", default.tolerance_ratio)),
            imperial_inch_to_mm=float(section.get("imperial_inch_to_mm", default.imperial_inch_to_mm)),
        )


@dataclass(frozen=True)
class SpecDimension:
    """Single parsed physical or material specification in canonical SI/metric form."""

    dimension_key: str
    canonical_value: float | str
    canonical_unit: str
    raw_token: str
    source_kind: str
    priority: int
    char_start: int
    char_end: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension_key": self.dimension_key,
            "canonical_value": self.canonical_value,
            "canonical_unit": self.canonical_unit,
            "raw_token": self.raw_token,
            "source_kind": self.source_kind,
            "priority": self.priority,
            "char_start": self.char_start,
            "char_end": self.char_end,
        }


@dataclass(frozen=True)
class UnitConflictRecord:
    """Audit record emitted when two specification tokens conflict on one dimension (TRAP-19)."""

    dimension_key: str
    winning_value: float | str
    winning_unit: str
    winning_source: str
    discarded_value: float | str
    discarded_unit: str
    discarded_source: str
    arbitration_reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimension_key": self.dimension_key,
            "winning_value": self.winning_value,
            "winning_unit": self.winning_unit,
            "winning_source": self.winning_source,
            "discarded_value": self.discarded_value,
            "discarded_unit": self.discarded_unit,
            "discarded_source": self.discarded_source,
            "arbitration_reason": self.arbitration_reason,
        }


@dataclass(frozen=True)
class ParsedSpecBundle:
    """Arbitrated specification set extracted from an industrial buyer query."""

    normalized_text: str
    dimensions: dict[str, SpecDimension] = field(default_factory=dict)
    conflicts: tuple[UnitConflictRecord, ...] = field(default_factory=tuple)
    raw_candidates_count: int = 0

    def to_flat_specs(self) -> dict[str, float | str]:
        return {k: v.canonical_value for k, v in self.dimensions.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "dimensions": {k: v.to_dict() for k, v in sorted(self.dimensions.items())},
            "conflicts": [c.to_dict() for c in self.conflicts],
            "raw_candidates_count": self.raw_candidates_count,
        }


@dataclass(frozen=True)
class SpecCompatibilityReport:
    """Compatibility score and hard-mismatch breakdown between query and catalog specs."""

    compatibility_score: float
    matched_keys: tuple[str, ...]
    mismatched_keys: tuple[str, ...]
    hard_conflict: bool
    details: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "compatibility_score": round(self.compatibility_score, 4),
            "matched_keys": list(self.matched_keys),
            "mismatched_keys": list(self.mismatched_keys),
            "hard_conflict": self.hard_conflict,
            "details": list(self.details),
        }
