"""Public contracts for multi-channel MRO catalog fusion and epoch-bound caching."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FusionWeights:
    """Calibrated channel weights and cache parameters for MRO candidate ranking."""

    rrf_k: float = 12.0
    weight_exact_alias: float = 0.42
    weight_typo: float = 0.24
    weight_spec: float = 0.22
    weight_series: float = 0.12
    spec_conflict_penalty: float = 0.38
    cache_capacity: int = 256

    @classmethod
    def from_rules_dict(cls, rules: dict[str, Any]) -> FusionWeights:
        section = rules.get("fusion", {})
        return cls(
            rrf_k=float(section.get("rrf_k", cls.rrf_k)),
            weight_exact_alias=float(section.get("weight_exact_alias", cls.weight_exact_alias)),
            weight_typo=float(section.get("weight_typo", cls.weight_typo)),
            weight_spec=float(section.get("weight_spec", cls.weight_spec)),
            weight_series=float(section.get("weight_series", cls.weight_series)),
            spec_conflict_penalty=float(section.get("spec_conflict_penalty", cls.spec_conflict_penalty)),
            cache_capacity=int(section.get("cache_capacity", cls.cache_capacity)),
        )


@dataclass(frozen=True)
class ChannelScore:
    """Per-channel signal breakdown used in multi-channel rank fusion (TRAP-50)."""

    exact_alias_score: float
    typo_score: float
    spec_score: float
    series_brand_score: float
    rrf_component: float
    hard_spec_conflict: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "exact_alias_score": round(self.exact_alias_score, 4),
            "typo_score": round(self.typo_score, 4),
            "spec_score": round(self.spec_score, 4),
            "series_brand_score": round(self.series_brand_score, 4),
            "rrf_component": round(self.rrf_component, 4),
            "hard_spec_conflict": self.hard_spec_conflict,
        }


@dataclass(frozen=True)
class MatchedPartCandidate:
    """Ranked catalog SKU candidate with fused score and per-channel attribution."""

    canonical_sku: str
    brand: str
    category: str
    title: str
    lifecycle_status: str
    fused_score: float
    channels: ChannelScore
    matched_spec_keys: tuple[str, ...] = field(default_factory=tuple)
    mismatched_spec_keys: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_sku": self.canonical_sku,
            "brand": self.brand,
            "category": self.category,
            "title": self.title,
            "lifecycle_status": self.lifecycle_status,
            "fused_score": round(self.fused_score, 4),
            "channels": self.channels.to_dict(),
            "matched_spec_keys": list(self.matched_spec_keys),
            "mismatched_spec_keys": list(self.mismatched_spec_keys),
        }


@dataclass(frozen=True)
class CacheStats:
    """Telemetry for snapshot-hash-keyed normalization cache (TRAP-54)."""

    active_epoch_hash: str | None
    entries: int
    capacity: int
    hits: int
    misses: int
    epoch_invalidations: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_epoch_hash": self.active_epoch_hash,
            "entries": self.entries,
            "capacity": self.capacity,
            "hits": self.hits,
            "misses": self.misses,
            "epoch_invalidations": self.epoch_invalidations,
        }


@dataclass(frozen=True)
class NormalizationIntent:
    """End-to-end normalized MRO intent including active substitute and audit metadata."""

    query_id: str
    raw_query: str
    buyer_org: str
    cleaned_code: str
    compact_code: str
    detected_brand: str | None
    snapshot_id: str
    snapshot_hash: str
    status: str
    resolved_sku: str | None
    terminal_sku: str | None
    confidence: float
    substitution_hops: int
    substitution_path: tuple[str, ...]
    cycle_detected: bool
    unit_conflicts: tuple[dict[str, Any], ...]
    parsed_specs: dict[str, Any]
    candidates: tuple[MatchedPartCandidate, ...]
    cache_hit: bool = False
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    def with_cache_hit(self, hit: bool) -> NormalizationIntent:
        return NormalizationIntent(
            query_id=self.query_id,
            raw_query=self.raw_query,
            buyer_org=self.buyer_org,
            cleaned_code=self.cleaned_code,
            compact_code=self.compact_code,
            detected_brand=self.detected_brand,
            snapshot_id=self.snapshot_id,
            snapshot_hash=self.snapshot_hash,
            status=self.status,
            resolved_sku=self.resolved_sku,
            terminal_sku=self.terminal_sku,
            confidence=self.confidence,
            substitution_hops=self.substitution_hops,
            substitution_path=self.substitution_path,
            cycle_detected=self.cycle_detected,
            unit_conflicts=self.unit_conflicts,
            parsed_specs=self.parsed_specs,
            candidates=self.candidates,
            cache_hit=hit,
            diagnostics=self.diagnostics,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "raw_query": self.raw_query,
            "buyer_org": self.buyer_org,
            "cleaned_code": self.cleaned_code,
            "compact_code": self.compact_code,
            "detected_brand": self.detected_brand,
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "status": self.status,
            "resolved_sku": self.resolved_sku,
            "terminal_sku": self.terminal_sku,
            "confidence": round(self.confidence, 4),
            "substitution_hops": self.substitution_hops,
            "substitution_path": list(self.substitution_path),
            "cycle_detected": self.cycle_detected,
            "unit_conflicts": list(self.unit_conflicts),
            "parsed_specs": dict(self.parsed_specs),
            "candidates": [c.to_dict() for c in self.candidates],
            "cache_hit": self.cache_hit,
            "diagnostics": list(self.diagnostics),
        }
