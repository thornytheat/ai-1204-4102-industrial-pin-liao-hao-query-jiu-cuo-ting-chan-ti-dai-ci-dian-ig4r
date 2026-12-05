"""Module M2: Industrial MRO specification and unit parser with conflict arbitration."""

from b2b_part_normalizer.spec_unit_parser.contracts import (
    ParsedSpecBundle,
    SpecCompatibilityReport,
    SpecDimension,
    SpecParserConfig,
    UnitConflictRecord,
)
from b2b_part_normalizer.spec_unit_parser.service import SpecUnitParserService

__all__ = [
    "ParsedSpecBundle",
    "SpecCompatibilityReport",
    "SpecDimension",
    "SpecParserConfig",
    "SpecUnitParserService",
    "UnitConflictRecord",
]
