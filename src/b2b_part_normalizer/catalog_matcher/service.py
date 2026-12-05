"""Service facade for Module M6: end-to-end MRO catalog matching and intent synthesis."""

from __future__ import annotations

from pathlib import Path

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.catalog_matcher.contracts import (
    CacheStats,
    FusionWeights,
    NormalizationIntent,
)
from b2b_part_normalizer.catalog_matcher.fusion_ranker import (
    EpochBoundLruCache,
    fuse_multichannel_candidates,
)
from b2b_part_normalizer.core.catalog_store import InvalidRequestError, load_mro_rules
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService
from b2b_part_normalizer.sku_code_cleaner.service import SkuCodeCleanerService
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService
from b2b_part_normalizer.typo_corrector.service import TypoCorrectorService


class CatalogMatcherService:
    """Orchestrates cleaning, spec arbitration, typo recall, rank fusion, caching, and EOL hops."""

    def __init__(
        self,
        cleaner: SkuCodeCleanerService,
        spec_parser: SpecUnitParserService,
        snapshots: AliasSnapshotService,
        eol_service: EolSubstituteService,
        typo_corrector: TypoCorrectorService,
        *,
        weights: FusionWeights | None = None,
        rules_path: Path | None = None,
    ) -> None:
        self._cleaner = cleaner
        self._spec_parser = spec_parser
        self._snapshots = snapshots
        self._eol = eol_service
        self._typo = typo_corrector
        self._weights = weights or FusionWeights.from_rules_dict(load_mro_rules(rules_path))
        self._cache = EpochBoundLruCache(capacity=self._weights.cache_capacity)

    @property
    def cache_stats(self) -> CacheStats:
        return self._cache.stats()

    def invalidate_cache(self) -> int:
        return self._cache.clear()

    def normalize_query(
        self,
        raw_query: str,
        *,
        query_id: str = "Q-ADHOC",
        buyer_org: str = "default-org",
        top_k: int = 5,
        use_cache: bool = True,
    ) -> NormalizationIntent:
        """Normalize a raw buyer MRO query against the currently active dictionary snapshot."""
        if not isinstance(raw_query, str):
            raise InvalidRequestError("raw_query must be a string")

        manifest = self._snapshots.get_active_snapshot()
        cleaned = self._cleaner.clean_query(raw_query)
        cache_key = f"{cleaned.normalized_text}|k={top_k}"

        if use_cache:
            cached = self._cache.get(cache_key, manifest.snapshot_hash)
            if cached is not None:
                return NormalizationIntent(
                    query_id=query_id,
                    raw_query=raw_query,
                    buyer_org=buyer_org,
                    cleaned_code=cached.cleaned_code,
                    compact_code=cached.compact_code,
                    detected_brand=cached.detected_brand,
                    snapshot_id=cached.snapshot_id,
                    snapshot_hash=cached.snapshot_hash,
                    status=cached.status,
                    resolved_sku=cached.resolved_sku,
                    terminal_sku=cached.terminal_sku,
                    confidence=cached.confidence,
                    substitution_hops=cached.substitution_hops,
                    substitution_path=cached.substitution_path,
                    cycle_detected=cached.cycle_detected,
                    unit_conflicts=cached.unit_conflicts,
                    parsed_specs=cached.parsed_specs,
                    candidates=cached.candidates,
                    cache_hit=True,
                    diagnostics=cached.diagnostics,
                )

        spec_bundle = self._spec_parser.parse_cleaned_result(cleaned)
        parts = self._snapshots.get_parts_map(manifest.snapshot_id)
        alias_lookup = self._snapshots.get_alias_lookup(manifest.snapshot_id)

        diagnostics: list[str] = list(cleaned.warnings)
        if spec_bundle.conflicts:
            diagnostics.append(f"unit_conflicts_arbitrated:{len(spec_bundle.conflicts)}")

        exact_sku = self._snapshots.resolve_direct_alias(cleaned.primary_code, manifest.snapshot_id)
        if exact_sku is None and cleaned.detected_brand and cleaned.primary_code.startswith(cleaned.detected_brand + "-"):
            unbranded = cleaned.primary_code[len(cleaned.detected_brand) + 1 :]
            exact_sku = self._snapshots.resolve_direct_alias(unbranded, manifest.snapshot_id)

        typo_outcome = self._typo.correct_cleaned_result(cleaned, alias_lookup, top_k=max(top_k, 5))
        if typo_outcome.fallback_reason:
            diagnostics.append(f"typo_fallback:{typo_outcome.fallback_reason}")

        spec_reports = {
            sku: self._spec_parser.evaluate_compatibility(spec_bundle, part.specs)
            for sku, part in parts.items()
        }

        ranked = fuse_multichannel_candidates(
            cleaned=cleaned,
            parts=parts,
            exact_sku=exact_sku,
            typo_outcome=typo_outcome,
            spec_reports=spec_reports,
            weights=self._weights,
            top_k=top_k,
        )

        if not ranked:
            intent = NormalizationIntent(
                query_id=query_id,
                raw_query=raw_query,
                buyer_org=buyer_org,
                cleaned_code=cleaned.primary_code,
                compact_code=cleaned.compact_code,
                detected_brand=cleaned.detected_brand,
                snapshot_id=manifest.snapshot_id,
                snapshot_hash=manifest.snapshot_hash,
                status="unmatched_zero_hit",
                resolved_sku=None,
                terminal_sku=None,
                confidence=0.0,
                substitution_hops=0,
                substitution_path=(),
                cycle_detected=False,
                unit_conflicts=tuple(c.to_dict() for c in spec_bundle.conflicts),
                parsed_specs=spec_bundle.to_flat_specs(),
                candidates=(),
                cache_hit=False,
                diagnostics=tuple(diagnostics + ["no_catalog_candidate_matched"]),
            )
            if use_cache:
                self._cache.put(cache_key, manifest.snapshot_hash, intent)
            return intent

        best = ranked[0]
        eol_res = self._eol.resolve_substitution(best.canonical_sku, snapshot_id=manifest.snapshot_id)
        sub_path = [best.canonical_sku] + [hop.target_sku for hop in eol_res.hops]

        if eol_res.cycle_detected:
            status = "degraded_cycle_detected"
            diagnostics.append(
                "eol_cycle:" + "->".join(eol_res.cycle_diagnostic.cycle_path if eol_res.cycle_diagnostic else ())
            )
        elif eol_res.hop_count > 0:
            status = "substituted"
        else:
            status = "resolved"

        intent = NormalizationIntent(
            query_id=query_id,
            raw_query=raw_query,
            buyer_org=buyer_org,
            cleaned_code=cleaned.primary_code,
            compact_code=cleaned.compact_code,
            detected_brand=cleaned.detected_brand,
            snapshot_id=manifest.snapshot_id,
            snapshot_hash=manifest.snapshot_hash,
            status=status,
            resolved_sku=best.canonical_sku,
            terminal_sku=eol_res.terminal_sku,
            confidence=best.fused_score,
            substitution_hops=eol_res.hop_count,
            substitution_path=tuple(sub_path),
            cycle_detected=eol_res.cycle_detected,
            unit_conflicts=tuple(c.to_dict() for c in spec_bundle.conflicts),
            parsed_specs=spec_bundle.to_flat_specs(),
            candidates=tuple(ranked),
            cache_hit=False,
            diagnostics=tuple(diagnostics),
        )
        if use_cache:
            self._cache.put(cache_key, manifest.snapshot_hash, intent)
        return intent
