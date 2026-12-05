"""Weighted Damerau-Levenshtein correction with empty-candidate safety guard (TRAP-43)."""

from __future__ import annotations

import re

from b2b_part_normalizer.typo_corrector.contracts import (
    CorrectionCandidate,
    CorrectionOutcome,
    CorrectorPolicy,
    EditOperation,
)


def build_confusion_lookup(policy: CorrectorPolicy) -> dict[tuple[str, str], float]:
    """Expand symmetric confusion rules into an O(1) pair-cost table."""
    table: dict[tuple[str, str], float] = {}
    for rule in policy.confusion_rules:
        a = rule.char_a.upper()
        b = rule.char_b.upper()
        table[(a, b)] = rule.cost
        table[(b, a)] = rule.cost
    return table


def _compact_alnum(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def _substitution_cost(a: str, b: str, confusion_table: dict[tuple[str, str], float]) -> float:
    if a == b:
        return 0.0
    return confusion_table.get((a, b), 1.0)


def weighted_damerau_with_edits(
    source: str,
    target: str,
    policy: CorrectorPolicy,
    confusion_table: dict[tuple[str, str], float] | None = None,
) -> tuple[float, list[EditOperation]]:
    """Compute weighted Optimal String Alignment distance and recover minimal edit script."""
    table = confusion_table if confusion_table is not None else build_confusion_lookup(policy)
    m = len(source)
    n = len(target)
    dp: list[list[float]] = [[0.0] * (n + 1) for _ in range(m + 1)]
    back: list[list[str]] = [[""] * (n + 1) for _ in range(m + 1)]

    for i in range(1, m + 1):
        dp[i][0] = float(i)
        back[i][0] = "delete"
    for j in range(1, n + 1):
        dp[0][j] = float(j)
        back[0][j] = "insert"

    for i in range(1, m + 1):
        ch_s = source[i - 1]
        for j in range(1, n + 1):
            ch_t = target[j - 1]
            sub_cost = _substitution_cost(ch_s, ch_t, table)
            best_val = dp[i - 1][j - 1] + sub_cost
            best_op = "match" if sub_cost == 0.0 else "substitute"

            del_val = dp[i - 1][j] + 1.0
            if del_val < best_val:
                best_val = del_val
                best_op = "delete"

            ins_val = dp[i][j - 1] + 1.0
            if ins_val < best_val:
                best_val = ins_val
                best_op = "insert"

            if i > 1 and j > 1 and source[i - 1] == target[j - 2] and source[i - 2] == target[j - 1]:
                trans_val = dp[i - 2][j - 2] + policy.transposition_cost
                if trans_val < best_val:
                    best_val = trans_val
                    best_op = "transpose"

            dp[i][j] = best_val
            back[i][j] = best_op

    edits: list[EditOperation] = []
    i, j = m, n
    while i > 0 or j > 0:
        op = back[i][j]
        if op == "match":
            i -= 1
            j -= 1
        elif op == "substitute":
            cost = _substitution_cost(source[i - 1], target[j - 1], table)
            edits.append(EditOperation("substitute", i - 1, source[i - 1], target[j - 1], cost))
            i -= 1
            j -= 1
        elif op == "delete":
            edits.append(EditOperation("delete", i - 1, source[i - 1], "", 1.0))
            i -= 1
        elif op == "insert":
            edits.append(EditOperation("insert", i, "", target[j - 1], 1.0))
            j -= 1
        elif op == "transpose":
            edits.append(
                EditOperation(
                    "transpose",
                    i - 2,
                    source[i - 2 : i],
                    target[j - 2 : j],
                    policy.transposition_cost,
                )
            )
            i -= 2
            j -= 2
        else:
            break

    edits.reverse()
    return dp[m][n], edits


def _bigram_jaccard(left: str, right: str) -> float:
    if len(left) < 2 or len(right) < 2:
        return 1.0 if left == right else 0.0
    a = {left[i : i + 2] for i in range(len(left) - 1)}
    b = {right[i : i + 2] for i in range(len(right) - 1)}
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def run_typo_correction(
    query_code: str,
    code_to_canonical: dict[str, str],
    policy: CorrectorPolicy,
    *,
    top_k: int = 5,
) -> CorrectionOutcome:
    """Rank fuzzy MRO code candidates with explicit empty-candidate guard (TRAP-43)."""
    compact_query = _compact_alnum(query_code)
    if not compact_query:
        return CorrectionOutcome(
            query_code=query_code,
            status="unmatched_zero_hit",
            best_candidate=None,
            candidates=(),
            evaluated_vocabulary_size=0,
            fallback_reason="empty_query_code",
        )

    if not code_to_canonical:
        return CorrectionOutcome(
            query_code=compact_query,
            status="unmatched_zero_hit",
            best_candidate=None,
            candidates=(),
            evaluated_vocabulary_size=0,
            fallback_reason="empty_catalog_vocabulary",
        )

    confusion_table = build_confusion_lookup(policy)
    max_len_diff = max(2, int(policy.max_weighted_distance) + 1)
    by_canonical: dict[str, CorrectionCandidate] = {}
    evaluated = 0

    for vocab_code, canonical_sku in sorted(code_to_canonical.items()):
        compact_vocab = _compact_alnum(vocab_code)
        if not compact_vocab:
            continue
        if abs(len(compact_query) - len(compact_vocab)) > max_len_diff:
            continue
        evaluated += 1
        if len(compact_query) >= 6 and len(compact_vocab) >= 6:
            if _bigram_jaccard(compact_query, compact_vocab) < 0.15:
                continue

        distance, edits = weighted_damerau_with_edits(compact_query, compact_vocab, policy, confusion_table)
        if distance > policy.max_weighted_distance:
            continue
        denom = float(max(len(compact_query), len(compact_vocab), 1))
        confidence = max(0.0, 1.0 - (distance / denom))
        if confidence < policy.min_confidence:
            continue

        candidate = CorrectionCandidate(
            matched_code=vocab_code,
            canonical_sku=canonical_sku,
            weighted_distance=distance,
            confidence=confidence,
            edits=tuple(edits),
        )
        existing = by_canonical.get(canonical_sku)
        if existing is None or (candidate.weighted_distance, -candidate.confidence, candidate.matched_code) < (
            existing.weighted_distance,
            -existing.confidence,
            existing.matched_code,
        ):
            by_canonical[canonical_sku] = candidate

    if not by_canonical:
        return CorrectionOutcome(
            query_code=compact_query,
            status="unmatched_zero_hit",
            best_candidate=None,
            candidates=(),
            evaluated_vocabulary_size=evaluated,
            fallback_reason="no_candidate_within_distance_threshold",
        )

    ranked = sorted(
        by_canonical.values(),
        key=lambda c: (c.weighted_distance, -c.confidence, c.canonical_sku),
    )[: max(1, top_k)]
    best = ranked[0]
    status = "exact_match" if best.weighted_distance == 0.0 else "typo_corrected"
    return CorrectionOutcome(
        query_code=compact_query,
        status=status,
        best_candidate=best,
        candidates=tuple(ranked),
        evaluated_vocabulary_size=evaluated,
        fallback_reason=None,
    )
