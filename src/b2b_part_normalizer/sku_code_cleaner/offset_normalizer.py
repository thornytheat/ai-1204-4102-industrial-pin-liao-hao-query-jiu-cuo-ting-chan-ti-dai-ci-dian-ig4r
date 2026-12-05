"""Character-aligned industrial part-number normalizer (TRAP-45 offset integrity)."""

from __future__ import annotations

import re
import unicodedata

from b2b_part_normalizer.sku_code_cleaner.contracts import (
    CharOffsetSpan,
    CleanedCodeResult,
    CleanerConfig,
    SegmentToken,
)

ZERO_WIDTH_CHARS = {"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060"}
SPEC_LIKE_RE = re.compile(
    r"^(?:(?:AC|DC)?\d+(?:\.\d+)?(?:V|VAC|VDC|A|MA|HZ|KW|W|MPA|BAR|PSI|MM|CM|IN)|"
    r"M\d+(?:[X*]\d+(?:\.\d+)?)?|DN\d+|OD\d+(?:\.\d+)?(?:MM)?|ID\d+(?:\.\d+)?(?:MM)?|"
    r"L\d+(?:\.\d+)?(?:MM)?|IP\d{2}|SUS\d{3}|G\d/\d|R\d/\d|\d/\d\"?)$"
)
ALNUM_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,}$")


def normalize_char_with_provenance(
    ch: str,
    dash_set: set[str],
    slash_set: set[str],
) -> tuple[str, str]:
    """Normalize one Unicode character into canonical ASCII while naming the transform."""
    if ch in ZERO_WIDTH_CHARS:
        return "", "drop_zero_width"
    if ch in dash_set:
        return "-", "unify_dash"
    if ch in slash_set:
        return "/", "unify_slash"
    if ch in {"×", "＊"}:
        return "X", "unify_multiply"
    if ch in {"“", "”", "＂", "″"}:
        return '"', "unify_inch_quote"
    if ch in {"：", ":"}:
        return ":", "unify_colon"
    if ch in {"，", ",", "；", ";"}:
        return " ", "separator_space"
    if ch.isspace() or ch == "\u3000":
        return " ", "normalize_space"

    nfkc = unicodedata.normalize("NFKC", ch)
    if nfkc != ch:
        cleaned = []
        for sub in nfkc:
            if sub in dash_set:
                cleaned.append("-")
            elif sub in slash_set:
                cleaned.append("/")
            else:
                cleaned.append(sub.upper() if sub.isascii() else sub)
        return "".join(cleaned), "nfkc_fullwidth"

    if ch.isascii():
        upper = ch.upper()
        return upper, ("uppercase" if upper != ch else "identity")
    return ch, "passthrough_unicode"


def build_offset_aligned_stream(
    raw_query: str,
    config: CleanerConfig,
) -> tuple[str, list[CharOffsetSpan], list[str]]:
    """Convert raw query into normalized text with per-character raw offset spans (TRAP-45)."""
    dash_set = set(config.dash_chars)
    slash_set = set(config.slash_chars)
    norm_chars: list[str] = []
    spans: list[CharOffsetSpan] = []
    warnings: list[str] = []

    raw_len = len(raw_query)
    idx = 0
    while idx < raw_len:
        ch = raw_query[idx]
        mapped, transform = normalize_char_with_provenance(ch, dash_set, slash_set)
        if not mapped:
            if transform == "drop_zero_width":
                warnings.append(f"dropped_zero_width_at_{idx}")
            idx += 1
            continue

        for sub in mapped:
            if sub == " " and (not norm_chars or norm_chars[-1] == " "):
                continue
            if sub == "-" and norm_chars and norm_chars[-1] == "-":
                continue
            norm_idx = len(norm_chars)
            norm_chars.append(sub)
            spans.append(
                CharOffsetSpan(
                    norm_index=norm_idx,
                    raw_start=idx,
                    raw_end=idx + 1,
                    raw_char=ch,
                    norm_char=sub,
                    transform=transform,
                )
            )
        idx += 1

    while norm_chars and norm_chars[-1] == " ":
        norm_chars.pop()
        spans.pop()

    return "".join(norm_chars), spans, warnings


def strip_leading_label(
    text: str,
    spans: list[CharOffsetSpan],
    config: CleanerConfig,
) -> tuple[str, list[CharOffsetSpan], str | None]:
    """Strip buyer label prefixes like 'P/N:' or '料号:' while re-indexing offset spans."""
    ordered_prefixes = sorted(config.strip_prefixes, key=len, reverse=True)
    for prefix in ordered_prefixes:
        norm_prefix = prefix.upper()
        if text.startswith(norm_prefix):
            cut = len(norm_prefix)
            while cut < len(text) and text[cut] in {" ", ":", "-", "#"}:
                cut += 1
            trimmed_text = text[cut:]
            reindexed: list[CharOffsetSpan] = []
            for new_idx, old_span in enumerate(spans[cut:]):
                reindexed.append(
                    CharOffsetSpan(
                        norm_index=new_idx,
                        raw_start=old_span.raw_start,
                        raw_end=old_span.raw_end,
                        raw_char=old_span.raw_char,
                        norm_char=old_span.norm_char,
                        transform=old_span.transform,
                    )
                )
            return trimmed_text, reindexed, prefix
    return text, spans, None


def map_norm_span_to_raw(
    offset_map: tuple[CharOffsetSpan, ...] | list[CharOffsetSpan],
    norm_start: int,
    norm_end: int,
) -> tuple[int, int]:
    """Project a [norm_start, norm_end) slice back to exact [raw_start, raw_end) coordinates."""
    if not offset_map or norm_start >= norm_end:
        return (0, 0)
    clamped_start = max(0, min(norm_start, len(offset_map) - 1))
    clamped_end = max(clamped_start + 1, min(norm_end, len(offset_map)))
    raw_start = offset_map[clamped_start].raw_start
    raw_end = offset_map[clamped_end - 1].raw_end
    return (raw_start, raw_end)


def classify_segment(token_text: str, known_brands: set[str]) -> str:
    """Classify a normalized token as brand, spec, part_code, or descriptive_text."""
    if token_text in known_brands:
        return "brand"
    if SPEC_LIKE_RE.match(token_text):
        return "spec"
    has_digit = any(ch.isdigit() for ch in token_text)
    has_alpha = any("A" <= ch <= "Z" for ch in token_text)
    if (has_digit and has_alpha) or (has_digit and "-" in token_text):
        return "part_code"
    if has_digit and len(token_text) >= 4 and token_text.isdigit():
        return "part_code"
    return "descriptive_text"


def extract_segments(
    text: str,
    spans: list[CharOffsetSpan],
    config: CleanerConfig,
) -> list[SegmentToken]:
    """Split normalized query into whitespace tokens with raw offset provenance."""
    known_brands = {b.upper() for b in config.known_brands}
    segments: list[SegmentToken] = []
    pos = 0
    length = len(text)
    while pos < length:
        if text[pos] == " ":
            pos += 1
            continue
        end = pos
        while end < length and text[end] != " ":
            end += 1
        token_text = text[pos:end]
        raw_start, raw_end = map_norm_span_to_raw(spans, pos, end)
        kind = classify_segment(token_text, known_brands)
        segments.append(
            SegmentToken(
                text=token_text,
                norm_start=pos,
                norm_end=end,
                raw_start=raw_start,
                raw_end=raw_end,
                token_kind=kind,
            )
        )
        pos = end
    return segments


def canonicalize_code_token(token: str) -> str:
    """Convert slash/hyphen variants in a part token to canonical hyphenated SKU form."""
    replaced = token.replace("/", "-")
    replaced = re.sub(r"-{2,}", "-", replaced).strip("-")
    return replaced


def run_offset_normalization(raw_query: str, config: CleanerConfig) -> CleanedCodeResult:
    """Execute full part-number cleaning with character offset map preservation."""
    norm_text, spans, warnings = build_offset_aligned_stream(raw_query, config)
    trimmed_text, trimmed_spans, stripped_prefix = strip_leading_label(norm_text, spans, config)
    segments = extract_segments(trimmed_text, trimmed_spans, config)

    known_brands = {b.upper() for b in config.known_brands}
    detected_brand: str | None = None
    for seg in segments:
        if seg.token_kind == "brand":
            detected_brand = seg.text
            break
    if detected_brand is None:
        for seg in segments:
            upper_seg = canonicalize_code_token(seg.text)
            for brand in known_brands:
                if upper_seg.startswith(brand + "-"):
                    detected_brand = brand
                    break
            if detected_brand is not None:
                break

    code_candidates = [seg for seg in segments if seg.token_kind == "part_code"]
    primary_code = ""
    if code_candidates:
        best = max(
            code_candidates,
            key=lambda s: (
                1 if any("A" <= c <= "Z" for c in s.text) and any(c.isdigit() for c in s.text) else 0,
                len(s.text),
            ),
        )
        primary_code = canonicalize_code_token(best.text)
    else:
        for seg in segments:
            candidate = canonicalize_code_token(seg.text)
            if ALNUM_CODE_RE.match(candidate) and seg.token_kind != "brand":
                primary_code = candidate
                break

    if detected_brand and primary_code and not primary_code.startswith(detected_brand + "-"):
        prefixed_primary = f"{detected_brand}-{primary_code}"
    else:
        prefixed_primary = primary_code

    compact_code = re.sub(r"[^A-Z0-9]", "", prefixed_primary)
    if not compact_code:
        warnings.append("empty_part_code_after_cleaning")

    return CleanedCodeResult(
        raw_query=raw_query,
        normalized_text=trimmed_text,
        primary_code=prefixed_primary,
        compact_code=compact_code,
        detected_brand=detected_brand,
        stripped_prefix=stripped_prefix,
        offset_map=tuple(trimmed_spans),
        segments=tuple(segments),
        warnings=tuple(warnings),
    )
