"""Public contracts for SKU code cleaning and character offset alignment."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CharOffsetSpan:
    """Maps a single normalized character index back to its exact raw string slice."""

    norm_index: int
    raw_start: int
    raw_end: int
    raw_char: str
    norm_char: str
    transform: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "norm_index": self.norm_index,
            "raw_start": self.raw_start,
            "raw_end": self.raw_end,
            "raw_char": self.raw_char,
            "norm_char": self.norm_char,
            "transform": self.transform,
        }


@dataclass(frozen=True)
class SegmentToken:
    """Segmented part-number token with both normalized and raw character offsets."""

    text: str
    norm_start: int
    norm_end: int
    raw_start: int
    raw_end: int
    token_kind: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "norm_start": self.norm_start,
            "norm_end": self.norm_end,
            "raw_start": self.raw_start,
            "raw_end": self.raw_end,
            "token_kind": self.token_kind,
        }


@dataclass(frozen=True)
class CleanerConfig:
    """Configuration rules for prefix stripping, brand detection, and separators."""

    strip_prefixes: tuple[str, ...] = (
        "P/N:",
        "PN:",
        "P/N",
        "MODEL:",
        "MODEL#",
        "PART#",
        "SKU:",
        "料号:",
        "型号:",
        "编码:",
    )
    known_brands: tuple[str, ...] = (
        "SKF",
        "NSK",
        "FAG",
        "SCHNEIDER",
        "SMC",
        "FESTO",
        "OMRON",
        "SIEMENS",
        "PARKER",
        "MISUMI",
    )
    dash_chars: tuple[str, ...] = ("-", "‐", "‑", "‒", "–", "—", "−", "－", "_")
    slash_chars: tuple[str, ...] = ("/", "／", "\\", "＼")

    @classmethod
    def from_rules_dict(cls, rules: dict[str, Any]) -> CleanerConfig:
        section = rules.get("cleaner", {})
        return cls(
            strip_prefixes=tuple(section.get("strip_prefixes", cls.strip_prefixes)),
            known_brands=tuple(section.get("known_brands", cls.known_brands)),
            dash_chars=tuple(section.get("dash_chars", cls.dash_chars)),
            slash_chars=tuple(section.get("slash_chars", cls.slash_chars)),
        )


@dataclass(frozen=True)
class CleanedCodeResult:
    """Normalized part query together with exact character offset provenance."""

    raw_query: str
    normalized_text: str
    primary_code: str
    compact_code: str
    detected_brand: str | None
    stripped_prefix: str | None
    offset_map: tuple[CharOffsetSpan, ...] = field(default_factory=tuple)
    segments: tuple[SegmentToken, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_query": self.raw_query,
            "normalized_text": self.normalized_text,
            "primary_code": self.primary_code,
            "compact_code": self.compact_code,
            "detected_brand": self.detected_brand,
            "stripped_prefix": self.stripped_prefix,
            "offset_count": len(self.offset_map),
            "segments": [seg.to_dict() for seg in self.segments],
            "warnings": list(self.warnings),
        }
