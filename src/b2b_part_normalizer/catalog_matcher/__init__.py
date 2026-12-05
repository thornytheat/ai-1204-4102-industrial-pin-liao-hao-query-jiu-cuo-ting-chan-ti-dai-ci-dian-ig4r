"""Module M6: Multi-channel code+spec rank fusion with snapshot-hash cache invalidation."""

from b2b_part_normalizer.catalog_matcher.contracts import (
    CacheStats,
    ChannelScore,
    FusionWeights,
    MatchedPartCandidate,
    NormalizationIntent,
)
from b2b_part_normalizer.catalog_matcher.service import CatalogMatcherService

__all__ = [
    "CacheStats",
    "CatalogMatcherService",
    "ChannelScore",
    "FusionWeights",
    "MatchedPartCandidate",
    "NormalizationIntent",
]
