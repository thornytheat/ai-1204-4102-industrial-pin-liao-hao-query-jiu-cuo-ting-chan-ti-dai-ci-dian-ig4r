"""Module M4: End-of-life substitution graph with cycle detection and order-independent merging."""

from b2b_part_normalizer.eol_substitute.contracts import (
    CycleDiagnostic,
    EolGraphSummary,
    EquivalenceCluster,
    SubstitutionHop,
    SubstitutionResolution,
)
from b2b_part_normalizer.eol_substitute.service import EolSubstituteService

__all__ = [
    "CycleDiagnostic",
    "EolGraphSummary",
    "EolSubstituteService",
    "EquivalenceCluster",
    "SubstitutionHop",
    "SubstitutionResolution",
]
