"""Metric/imperial MRO specification extraction and priority conflict arbitration (TRAP-19)."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP

from b2b_part_normalizer.spec_unit_parser.contracts import (
    ParsedSpecBundle,
    SpecDimension,
    SpecParserConfig,
    UnitConflictRecord,
)

LABELED_VOLTAGE_RE = re.compile(
    r"(?:电压|COIL|VOLT(?:AGE)?)\s*[:=]\s*(AC|DC)?\s*(\d+(?:\.\d+)?)\s*(VAC|VDC|V)\b",
    re.IGNORECASE,
)
INLINE_VOLTAGE_RE = re.compile(
    r"(?<![A-Z0-9])(AC|DC)?(\d+(?:\.\d+)?)(VAC|VDC|V)(?![A-Z0-9])",
    re.IGNORECASE,
)
CURRENT_RE = re.compile(r"(?<![A-Z0-9])(\d+(?:\.\d+)?)\s*(MA|A)(?![A-Z0-9])", re.IGNORECASE)
PRESSURE_RE = re.compile(r"(?<![A-Z0-9])(\d+(?:\.\d+)?)\s*(MPA|BAR|PSI|KPA)(?![A-Z0-9])", re.IGNORECASE)
METRIC_THREAD_RE = re.compile(
    r"(?<![A-Z0-9])M(\d+(?:\.\d+)?)(?:\s*[X*]\s*(\d+(?:\.\d+)?))?(?![A-Z0-9])",
    re.IGNORECASE,
)
IMPERIAL_THREAD_RE = re.compile(
    r"(?<![A-Z0-9])(?:([GR])\s*)?(\d+)/(\d+)\s*(?:\"|IN\b|BSP|NPT|UNC)?",
    re.IGNORECASE,
)
DIAMETER_LABELED_RE = re.compile(
    r"(?<![A-Z0-9])(OD|ID|Φ|DN)\s*(\d+(?:\.\d+)?)\s*(MM|CM)?(?![A-Z0-9])",
    re.IGNORECASE,
)
LENGTH_RE = re.compile(r"(?<![A-Z0-9])L\s*(\d+(?:\.\d+)?)\s*(MM|CM)?(?![A-Z0-9])", re.IGNORECASE)
TOLERANCE_RE = re.compile(r"(?:±|\+/-)\s*(\d+(?:\.\d+)?)\s*(MM|UM)?", re.IGNORECASE)
IP_RATING_RE = re.compile(r"\b(IP\d{2})\b", re.IGNORECASE)
MATERIAL_RE = re.compile(r"\b(SUS304|SUS316L?|SS304|SS316|FKM|NBR|PTFE|BRASS)\b", re.IGNORECASE)


def _round_float(value: Decimal, places: int = 4) -> float:
    quant = Decimal("1." + "0" * places)
    return float(value.quantize(quant, rounding=ROUND_HALF_UP))


def _is_value_compatible(
    left: float | str,
    right: float | str,
    tolerance_ratio: float,
) -> bool:
    if isinstance(left, str) or isinstance(right, str):
        return str(left).upper() == str(right).upper()
    if left == right:
        return True
    denom = max(abs(left), abs(right), 1e-9)
    return abs(left - right) / denom <= tolerance_ratio


def extract_spec_candidates(text: str, config: SpecParserConfig) -> list[SpecDimension]:
    """Extract all candidate dimensional tokens from normalized MRO query text."""
    candidates: list[SpecDimension] = []
    pri = config.source_priority
    claimed_voltage_spans: list[tuple[int, int]] = []

    for match in LABELED_VOLTAGE_RE.finditer(text):
        prefix_kind = (match.group(1) or "").upper()
        val = float(match.group(2))
        unit_raw = match.group(3).upper()
        vtype = prefix_kind or ("AC" if unit_raw == "VAC" else ("DC" if unit_raw == "VDC" else ""))
        claimed_voltage_spans.append(match.span())
        candidates.append(
            SpecDimension(
                dimension_key="voltage_v",
                canonical_value=val,
                canonical_unit="V",
                raw_token=match.group(0),
                source_kind="explicit_labeled",
                priority=pri.get("explicit_labeled", 100),
                char_start=match.start(),
                char_end=match.end(),
            )
        )
        if vtype:
            candidates.append(
                SpecDimension(
                    dimension_key="voltage_type",
                    canonical_value=vtype,
                    canonical_unit="TYPE",
                    raw_token=match.group(0),
                    source_kind="explicit_labeled",
                    priority=pri.get("explicit_labeled", 100),
                    char_start=match.start(),
                    char_end=match.end(),
                )
            )

    for match in INLINE_VOLTAGE_RE.finditer(text):
        if any(s <= match.start() and match.end() <= e for s, e in claimed_voltage_spans):
            continue
        prefix_kind = (match.group(1) or "").upper()
        val = float(match.group(2))
        unit_raw = match.group(3).upper()
        vtype = prefix_kind or ("AC" if unit_raw == "VAC" else ("DC" if unit_raw == "VDC" else ""))
        candidates.append(
            SpecDimension(
                dimension_key="voltage_v",
                canonical_value=val,
                canonical_unit="V",
                raw_token=match.group(0),
                source_kind="inline_unit_value",
                priority=pri.get("inline_unit_value", 80),
                char_start=match.start(),
                char_end=match.end(),
            )
        )
        if vtype:
            candidates.append(
                SpecDimension(
                    dimension_key="voltage_type",
                    canonical_value=vtype,
                    canonical_unit="TYPE",
                    raw_token=match.group(0),
                    source_kind="inline_unit_value",
                    priority=pri.get("inline_unit_value", 80),
                    char_start=match.start(),
                    char_end=match.end(),
                )
            )

    for match in CURRENT_RE.finditer(text):
        val = Decimal(match.group(1))
        unit = match.group(2).upper()
        amps = _round_float(val / Decimal("1000") if unit == "MA" else val)
        candidates.append(
            SpecDimension(
                dimension_key="current_a",
                canonical_value=amps,
                canonical_unit="A",
                raw_token=match.group(0),
                source_kind="inline_unit_value",
                priority=pri.get("inline_unit_value", 80),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in PRESSURE_RE.finditer(text):
        val = Decimal(match.group(1))
        unit = match.group(2).upper()
        if unit == "MPA":
            mpa = _round_float(val)
        elif unit == "BAR":
            mpa = _round_float(val * Decimal("0.1"))
        elif unit == "KPA":
            mpa = _round_float(val * Decimal("0.001"))
        else:
            mpa = _round_float(val * Decimal("0.00689476"))
        candidates.append(
            SpecDimension(
                dimension_key="pressure_mpa",
                canonical_value=mpa,
                canonical_unit="MPa",
                raw_token=match.group(0),
                source_kind="inline_unit_value",
                priority=pri.get("inline_unit_value", 80),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in METRIC_THREAD_RE.finditer(text):
        nominal = float(match.group(1))
        if nominal > 120.0:
            continue
        candidates.append(
            SpecDimension(
                dimension_key="thread_metric_mm",
                canonical_value=nominal,
                canonical_unit="mm",
                raw_token=match.group(0),
                source_kind="standard_metric_code",
                priority=pri.get("standard_metric_code", 90),
                char_start=match.start(),
                char_end=match.end(),
            )
        )
        if match.group(2):
            candidates.append(
                SpecDimension(
                    dimension_key="thread_pitch_mm",
                    canonical_value=float(match.group(2)),
                    canonical_unit="mm",
                    raw_token=match.group(0),
                    source_kind="standard_metric_code",
                    priority=pri.get("standard_metric_code", 90),
                    char_start=match.start(),
                    char_end=match.end(),
                )
            )

    for match in IMPERIAL_THREAD_RE.finditer(text):
        prefix = (match.group(1) or "").upper()
        num = int(match.group(2))
        den = int(match.group(3))
        raw_tok = match.group(0)
        if den not in {2, 4, 8, 16, 32} or num <= 0 or num > den * 4:
            continue
        if not prefix and '"' not in raw_tok and not any(k in raw_tok.upper() for k in ("IN", "BSP", "NPT", "UNC")):
            continue
        frac_str = f"{num}/{den}"
        mm_val = _round_float((Decimal(num) / Decimal(den)) * Decimal(str(config.imperial_inch_to_mm)), 2)
        candidates.append(
            SpecDimension(
                dimension_key="thread_inch",
                canonical_value=frac_str,
                canonical_unit="in",
                raw_token=raw_tok,
                source_kind="imperial_conversion",
                priority=pri.get("imperial_conversion", 70),
                char_start=match.start(),
                char_end=match.end(),
            )
        )
        candidates.append(
            SpecDimension(
                dimension_key="nominal_mm",
                canonical_value=mm_val,
                canonical_unit="mm",
                raw_token=raw_tok,
                source_kind="imperial_conversion",
                priority=pri.get("imperial_conversion", 70),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in DIAMETER_LABELED_RE.finditer(text):
        tag = match.group(1).upper()
        val = Decimal(match.group(2))
        unit = (match.group(3) or "MM").upper()
        mm_val = _round_float(val * Decimal("10") if unit == "CM" else val, 2)
        if tag == "OD":
            dim_key = "od_mm"
            source_kind = "explicit_labeled"
        elif tag == "ID":
            dim_key = "bore_mm"
            source_kind = "explicit_labeled"
        elif tag == "DN":
            dim_key = "nominal_mm"
            source_kind = "standard_metric_code"
        else:
            dim_key = "od_mm"
            source_kind = "inline_unit_value"
        candidates.append(
            SpecDimension(
                dimension_key=dim_key,
                canonical_value=mm_val,
                canonical_unit="mm",
                raw_token=match.group(0),
                source_kind=source_kind,
                priority=pri.get(source_kind, 80),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in LENGTH_RE.finditer(text):
        val = Decimal(match.group(1))
        unit = (match.group(2) or "MM").upper()
        mm_val = _round_float(val * Decimal("10") if unit == "CM" else val, 2)
        candidates.append(
            SpecDimension(
                dimension_key="length_mm",
                canonical_value=mm_val,
                canonical_unit="mm",
                raw_token=match.group(0),
                source_kind="explicit_labeled",
                priority=pri.get("explicit_labeled", 100),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in TOLERANCE_RE.finditer(text):
        val = Decimal(match.group(1))
        unit = (match.group(2) or "MM").upper()
        mm_val = _round_float(val / Decimal("1000") if unit == "UM" else val, 5)
        candidates.append(
            SpecDimension(
                dimension_key="tolerance_mm",
                canonical_value=mm_val,
                canonical_unit="mm",
                raw_token=match.group(0),
                source_kind="inline_unit_value",
                priority=pri.get("inline_unit_value", 80),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in IP_RATING_RE.finditer(text):
        candidates.append(
            SpecDimension(
                dimension_key="ip_rating",
                canonical_value=match.group(1).upper(),
                canonical_unit="GRADE",
                raw_token=match.group(0),
                source_kind="standard_metric_code",
                priority=pri.get("standard_metric_code", 90),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    for match in MATERIAL_RE.finditer(text):
        mat = match.group(1).upper()
        if mat == "SS304":
            mat = "SUS304"
        elif mat == "SS316":
            mat = "SUS316"
        candidates.append(
            SpecDimension(
                dimension_key="material",
                canonical_value=mat,
                canonical_unit="GRADE",
                raw_token=match.group(0),
                source_kind="standard_metric_code",
                priority=pri.get("standard_metric_code", 90),
                char_start=match.start(),
                char_end=match.end(),
            )
        )

    return candidates


def arbitrate_spec_conflicts(
    normalized_text: str,
    candidates: list[SpecDimension],
    config: SpecParserConfig,
) -> ParsedSpecBundle:
    """Resolve conflicting candidates on the same dimension via deterministic priority (TRAP-19)."""
    grouped: dict[str, list[SpecDimension]] = {}
    for item in candidates:
        grouped.setdefault(item.dimension_key, []).append(item)

    winners: dict[str, SpecDimension] = {}
    conflicts: list[UnitConflictRecord] = []

    for dim_key in sorted(grouped):
        group = grouped[dim_key]
        ranked = sorted(group, key=lambda d: (-d.priority, d.char_start, str(d.canonical_value)))
        winner = ranked[0]
        winners[dim_key] = winner
        for challenger in ranked[1:]:
            if _is_value_compatible(winner.canonical_value, challenger.canonical_value, config.tolerance_ratio):
                continue
            if winner.priority > challenger.priority:
                reason = f"priority_precedence({winner.source_kind}:{winner.priority}>{challenger.source_kind}:{challenger.priority})"
            else:
                reason = f"equal_priority_earliest_span({winner.char_start}<{challenger.char_start})"
            conflicts.append(
                UnitConflictRecord(
                    dimension_key=dim_key,
                    winning_value=winner.canonical_value,
                    winning_unit=winner.canonical_unit,
                    winning_source=winner.source_kind,
                    discarded_value=challenger.canonical_value,
                    discarded_unit=challenger.canonical_unit,
                    discarded_source=challenger.source_kind,
                    arbitration_reason=reason,
                )
            )

    return ParsedSpecBundle(
        normalized_text=normalized_text,
        dimensions=winners,
        conflicts=tuple(conflicts),
        raw_candidates_count=len(candidates),
    )
