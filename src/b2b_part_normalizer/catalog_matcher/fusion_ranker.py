"""Multi-channel code+spec rank fusion (TRAP-50) and snapshot-hash LRU cache (TRAP-54)."""

from __future__ import annotations

from collections import OrderedDict
import re

from b2b_part_normalizer.alias_snapshot.contracts import CatalogPartRecord
from b2b_part_normalizer.catalog_matcher.contracts import (
    CacheStats,
    ChannelScore,
    FusionWeights,
    MatchedPartCandidate,
    NormalizationIntent,
)
from b2b_part_normalizer.sku_code_cleaner.contracts import CleanedCodeResult
from b2b_part_normalizer.spec_unit_parser.contracts import SpecCompatibilityReport
from b2b_part_normalizer.typo_corrector.contracts import CorrectionOutcome


def _series_tokens(text: str) -> set[str]:
    return {tok for tok in re.split(r"[^A-Z0-9]+", text.upper()) if len(tok) >= 2}


def compute_series_alignment(
    cleaned: CleanedCodeResult,
    part: CatalogPartRecord,
) -> float:
    """Measure brand prefix and alphanumeric series token overlap between query and catalog part."""
    query_tokens = _series_tokens(cleaned.primary_code + " " + cleaned.normalized_text)
    part_tokens = _series_tokens(part.canonical_sku + " " + part.brand)
    if not query_tokens or not part_tokens:
        return 0.0
    overlap = len(query_tokens & part_tokens) / len(part_tokens)
    brand_bonus = 0.0
    if cleaned.detected_brand:
        if cleaned.detected_brand.upper() == part.brand.upper():
            brand_bonus = 0.35
        else:
            brand_bonus = -0.25
    return max(0.0, min(1.0, overlap * 0.75 + brand_bonus))


def _rank_map(scores_by_sku: dict[str, float]) -> dict[str, int]:
    ordered = sorted(scores_by_sku.items(), key=lambda kv: (-kv[1], kv[0]))
    return {sku: idx + 1 for idx, (sku, _) in enumerate(ordered)}


def fuse_multichannel_candidates(
    cleaned: CleanedCodeResult,
    parts: dict[str, CatalogPartRecord],
    exact_sku: str | None,
    typo_outcome: CorrectionOutcome,
    spec_reports: dict[str, SpecCompatibilityReport],
    weights: FusionWeights,
    *,
    top_k: int = 5,
) -> list[MatchedPartCandidate]:
    """Combine exact/alias, typo, specification, and series signals via RRF + calibrated blend (TRAP-50)."""
    typo_map = {cand.canonical_sku: cand.confidence for cand in typo_outcome.candidates}
    candidate_skus: set[str] = set(typo_map.keys())
    if exact_sku and exact_sku in parts:
        candidate_skus.add(exact_sku)

    # Also include brand/series neighbors when query has specs or strong prefix overlap
    query_compact = cleaned.compact_code
    if query_compact:
        prefix = query_compact[:6]
        for sku, part in parts.items():
            sku_compact = re.sub(r"[^A-Z0-9]", "", sku.upper())
            if prefix and len(prefix) >= 4 and (prefix in sku_compact or sku_compact[:6] in query_compact):
                candidate_skus.add(sku)
            elif cleaned.detected_brand and part.brand.upper() == cleaned.detected_brand.upper():
                rep = spec_reports.get(sku)
                if rep is not None and rep.matched_keys and not rep.hard_conflict:
                    candidate_skus.add(sku)

    if not candidate_skus:
        return []

    exact_scores: dict[str, float] = {}
    typo_scores: dict[str, float] = {}
    spec_scores: dict[str, float] = {}
    series_scores: dict[str, float] = {}

    for sku in sorted(candidate_skus):
        part = parts[sku]
        exact_scores[sku] = 1.0 if sku == exact_sku else 0.0
        typo_scores[sku] = typo_map.get(sku, 0.0)
        rep = spec_reports.get(sku)
        spec_scores[sku] = rep.compatibility_score if rep is not None else 0.5
        series_scores[sku] = compute_series_alignment(cleaned, part)

    rank_exact = _rank_map(exact_scores)
    rank_typo = _rank_map(typo_scores)
    rank_spec = _rank_map(spec_scores)
    rank_series = _rank_map(series_scores)

    max_rrf = (
        weights.weight_exact_alias
        + weights.weight_typo
        + weights.weight_spec
        + weights.weight_series
    ) / (weights.rrf_k + 1.0)

    ranked_candidates: list[MatchedPartCandidate] = []
    for sku in sorted(candidate_skus):
        part = parts[sku]
        rep = spec_reports.get(sku)
        hard_conflict = rep.hard_conflict if rep is not None else False
        linear_score = (
            weights.weight_exact_alias * exact_scores[sku]
            + weights.weight_typo * typo_scores[sku]
            + weights.weight_spec * spec_scores[sku]
            + weights.weight_series * series_scores[sku]
        )
        rrf_raw = (
            (weights.weight_exact_alias / (weights.rrf_k + rank_exact[sku])) * (1.0 if exact_scores[sku] > 0 else 0.1)
            + (weights.weight_typo / (weights.rrf_k + rank_typo[sku])) * (1.0 if typo_scores[sku] > 0 else 0.1)
            + (weights.weight_spec / (weights.rrf_k + rank_spec[sku]))
            + (weights.weight_series / (weights.rrf_k + rank_series[sku]))
        )
        rrf_norm = min(1.0, rrf_raw / max(max_rrf, 1e-9))

        fused = 0.72 * linear_score + 0.28 * rrf_norm
        if hard_conflict:
            fused = max(0.0, fused - weights.spec_conflict_penalty)
        fused = max(0.0, min(1.0, fused))

        channel = ChannelScore(
            exact_alias_score=exact_scores[sku],
            typo_score=typo_scores[sku],
            spec_score=spec_scores[sku],
            series_brand_score=series_scores[sku],
            rrf_component=rrf_norm,
            hard_spec_conflict=hard_conflict,
        )
        ranked_candidates.append(
            MatchedPartCandidate(
                canonical_sku=sku,
                brand=part.brand,
                category=part.category,
                title=part.title,
                lifecycle_status=part.lifecycle_status,
                fused_score=fused,
                channels=channel,
                matched_spec_keys=rep.matched_keys if rep else (),
                mismatched_spec_keys=rep.mismatched_keys if rep else (),
            )
        )

    ranked_candidates.sort(
        key=lambda c: (
            -round(c.fused_score, 6),
            1 if c.channels.hard_spec_conflict else 0,
            -round(c.channels.spec_score, 6),
            c.canonical_sku,
        )
    )
    return ranked_candidates[: max(1, top_k)]


class EpochBoundLruCache:
    """In-memory LRU cache keyed by (query_key, snapshot_hash) with epoch eviction (TRAP-54)."""

    def __init__(self, capacity: int = 256) -> None:
        self._capacity = max(1, int(capacity))
        self._store: OrderedDict[tuple[str, str], NormalizationIntent] = OrderedDict()
        self._active_epoch_hash: str | None = None
        self._hits = 0
        self._misses = 0
        self._epoch_invalidations = 0

    def _sync_epoch(self, snapshot_hash: str) -> None:
        if self._active_epoch_hash is not None and self._active_epoch_hash != snapshot_hash:
            if self._store:
                self._epoch_invalidations += len(self._store)
                self._store.clear()
        self._active_epoch_hash = snapshot_hash

    def get(self, query_key: str, snapshot_hash: str) -> NormalizationIntent | None:
        """Fetch cached intent only when active snapshot_hash matches the cached epoch."""
        self._sync_epoch(snapshot_hash)
        composite = (query_key, snapshot_hash)
        entry = self._store.get(composite)
        if entry is None:
            self._misses += 1
            return None
        self._store.move_to_end(composite)
        self._hits += 1
        return entry.with_cache_hit(True)

    def put(self, query_key: str, snapshot_hash: str, intent: NormalizationIntent) -> None:
        """Store computed intent under the current snapshot_hash epoch."""
        self._sync_epoch(snapshot_hash)
        composite = (query_key, snapshot_hash)
        self._store[composite] = intent.with_cache_hit(False)
        self._store.move_to_end(composite)
        while len(self._store) > self._capacity:
            self._store.popitem(last=False)

    def clear(self) -> int:
        evicted = len(self._store)
        self._store.clear()
        if evicted:
            self._epoch_invalidations += evicted
        return evicted

    def stats(self) -> CacheStats:
        return CacheStats(
            active_epoch_hash=self._active_epoch_hash,
            entries=len(self._store),
            capacity=self._capacity,
            hits=self._hits,
            misses=self._misses,
            epoch_invalidations=self._epoch_invalidations,
        )
