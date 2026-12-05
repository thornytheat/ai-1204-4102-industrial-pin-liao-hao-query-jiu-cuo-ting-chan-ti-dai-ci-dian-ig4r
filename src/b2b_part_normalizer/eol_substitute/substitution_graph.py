"""EOL substitution graph traversal with cycle detection (TRAP-20) and order-independent merging (TRAP-22)."""

from __future__ import annotations

from b2b_part_normalizer.alias_snapshot.contracts import (
    AliasEntry,
    CatalogPartRecord,
    EolLinkEntry,
)
from b2b_part_normalizer.eol_substitute.contracts import (
    CycleDiagnostic,
    EquivalenceCluster,
    SubstitutionHop,
    SubstitutionResolution,
)


def _edge_sort_key(link: EolLinkEntry, parts: dict[str, CatalogPartRecord]) -> tuple[int, int, str]:
    """Deterministic ordering when a deprecated SKU has multiple outgoing substitutes."""
    grade_rank = 0 if link.compatibility_grade == "DROP_IN" else 1
    target_part = parts.get(link.target_sku)
    is_active_rank = 0 if (target_part and target_part.lifecycle_status == "ACTIVE") else 1
    priority = -(target_part.priority if target_part else 0)
    return (grade_rank, is_active_rank, f"{priority:05d}:{link.target_sku}")


def build_adjacency(
    eol_links: list[EolLinkEntry],
    parts: dict[str, CatalogPartRecord],
) -> dict[str, list[EolLinkEntry]]:
    """Build deterministic directed adjacency list for EOL substitution edges."""
    adjacency: dict[str, list[EolLinkEntry]] = {}
    for link in eol_links:
        adjacency.setdefault(link.source_sku, []).append(link)
    for src, links in adjacency.items():
        links.sort(key=lambda lk: _edge_sort_key(lk, parts))
    return adjacency


def detect_all_eol_cycles(
    eol_links: list[EolLinkEntry],
    parts: dict[str, CatalogPartRecord],
) -> list[CycleDiagnostic]:
    """Run 3-color DFS over the EOL graph to find all unique directed cycles (TRAP-20)."""
    adjacency = build_adjacency(eol_links, parts)
    nodes = sorted(set(adjacency.keys()) | {lk.target_sku for lk in eol_links})
    color: dict[str, int] = {node: 0 for node in nodes}
    stack: list[str] = []
    seen_canonical_cycles: set[tuple[str, ...]] = set()
    diagnostics: list[CycleDiagnostic] = []

    def canonicalize_cycle(cycle_nodes: list[str]) -> tuple[str, ...]:
        core = cycle_nodes[:-1]
        if not core:
            return tuple(cycle_nodes)
        min_idx = min(range(len(core)), key=lambda i: core[i])
        rotated = core[min_idx:] + core[:min_idx]
        return tuple(rotated + [rotated[0]])

    def dfs(node: str) -> None:
        color[node] = 1
        stack.append(node)
        for link in adjacency.get(node, ()):
            nxt = link.target_sku
            state = color.get(nxt, 0)
            if state == 1:
                idx = stack.index(nxt)
                raw_cycle = stack[idx:] + [nxt]
                canon = canonicalize_cycle(raw_cycle)
                if canon not in seen_canonical_cycles:
                    seen_canonical_cycles.add(canon)
                    diagnostics.append(
                        CycleDiagnostic(
                            entry_sku=canon[0],
                            cycle_path=canon,
                            severity="ERROR",
                        )
                    )
            elif state == 0:
                dfs(nxt)
        stack.pop()
        color[node] = 2

    for node in nodes:
        if color[node] == 0:
            dfs(node)

    return sorted(diagnostics, key=lambda d: d.cycle_path)


def resolve_eol_chain(
    start_sku: str,
    parts: dict[str, CatalogPartRecord],
    eol_links: list[EolLinkEntry],
    *,
    snapshot_id: str,
    snapshot_hash: str,
    max_hops: int = 16,
) -> SubstitutionResolution:
    """Traverse outgoing EOL links safely with cycle guarding and fallback selection (TRAP-20)."""
    sku = start_sku.strip().upper()
    adjacency = build_adjacency(eol_links, parts)

    if sku not in adjacency:
        part = parts.get(sku)
        if part is None:
            status = "unknown_sku"
            terminal = None
        elif part.lifecycle_status == "ACTIVE":
            status = "active_direct"
            terminal = sku
        else:
            status = "eol_no_substitute"
            terminal = sku
        return SubstitutionResolution(
            snapshot_id=snapshot_id,
            snapshot_hash=snapshot_hash,
            start_sku=sku,
            terminal_sku=terminal,
            status=status,
            hop_count=0,
            hops=(),
            cycle_detected=False,
        )

    visited_order: list[str] = [sku]
    visited_set: set[str] = {sku}
    hops: list[SubstitutionHop] = []
    current = sku
    cycle_diag: CycleDiagnostic | None = None
    alternative_terminals: list[str] = []

    while len(hops) < max_hops:
        outgoing = adjacency.get(current, [])
        if not outgoing:
            break
        chosen: EolLinkEntry | None = None
        for candidate_link in outgoing:
            if candidate_link.target_sku not in visited_set:
                if chosen is None:
                    chosen = candidate_link
                else:
                    target_part = parts.get(candidate_link.target_sku)
                    if target_part and target_part.lifecycle_status == "ACTIVE":
                        alternative_terminals.append(candidate_link.target_sku)
            elif chosen is None:
                cycle_start = visited_order.index(candidate_link.target_sku)
                cycle_path = tuple(visited_order[cycle_start:] + [candidate_link.target_sku])
                cycle_diag = CycleDiagnostic(entry_sku=sku, cycle_path=cycle_path, severity="ERROR")

        if chosen is None:
            break

        hops.append(
            SubstitutionHop(
                hop_index=len(hops) + 1,
                source_sku=chosen.source_sku,
                target_sku=chosen.target_sku,
                reason=chosen.reason,
                compatibility_grade=chosen.compatibility_grade,
            )
        )
        current = chosen.target_sku
        visited_order.append(current)
        visited_set.add(current)

        cur_part = parts.get(current)
        if cur_part and cur_part.lifecycle_status == "ACTIVE" and current not in adjacency:
            break

    if cycle_diag is not None:
        active_fallback = None
        for node in visited_order:
            p = parts.get(node)
            if p and p.lifecycle_status == "ACTIVE":
                active_fallback = node
                break
        if active_fallback is None and alternative_terminals:
            active_fallback = sorted(alternative_terminals)[0]
        return SubstitutionResolution(
            snapshot_id=snapshot_id,
            snapshot_hash=snapshot_hash,
            start_sku=sku,
            terminal_sku=active_fallback,
            status="degraded_cycle_detected",
            hop_count=len(hops),
            hops=tuple(hops),
            cycle_detected=True,
            cycle_diagnostic=cycle_diag,
            alternative_terminals=tuple(sorted(set(alternative_terminals))),
        )

    terminal_part = parts.get(current)
    status = "substituted_active" if (terminal_part and terminal_part.lifecycle_status == "ACTIVE") else "substituted_non_active"
    return SubstitutionResolution(
        snapshot_id=snapshot_id,
        snapshot_hash=snapshot_hash,
        start_sku=sku,
        terminal_sku=current,
        status=status,
        hop_count=len(hops),
        hops=tuple(hops),
        cycle_detected=False,
        alternative_terminals=tuple(sorted(set(alternative_terminals))),
    )


def merge_equivalence_clusters(
    parts: dict[str, CatalogPartRecord],
    aliases: list[AliasEntry],
    equivalence_pairs: list[tuple[str, str]] | None = None,
) -> list[EquivalenceCluster]:
    """Order-independent Union-Find equivalence merging with canonical root selection (TRAP-22)."""
    parent: dict[str, str] = {}

    def ensure(node: str) -> str:
        key = node.strip().upper()
        if key not in parent:
            parent[key] = key
        return key

    def find(node: str) -> str:
        root = node
        while parent[root] != root:
            root = parent[root]
        curr = node
        while parent[curr] != root:
            nxt = parent[curr]
            parent[curr] = root
            curr = nxt
        return root

    def union(left: str, right: str) -> None:
        rl = find(ensure(left))
        rr = find(ensure(right))
        if rl == rr:
            return
        if rl < rr:
            parent[rr] = rl
        else:
            parent[rl] = rr

    for sku in sorted(parts):
        ensure(sku)
    for alias in aliases:
        union(alias.alias_code, alias.canonical_sku)
    if equivalence_pairs:
        for left, right in equivalence_pairs:
            union(left, right)

    buckets: dict[str, list[str]] = {}
    for node in sorted(parent):
        root = find(node)
        buckets.setdefault(root, []).append(node)

    def rep_sort_key(code: str) -> tuple[int, int, int, str]:
        part = parts.get(code)
        is_catalog = 0 if part is not None else 1
        is_active = 0 if (part is not None and part.lifecycle_status == "ACTIVE") else 1
        neg_priority = -(part.priority if part is not None else 0)
        return (is_catalog, is_active, neg_priority, code)

    clusters: list[EquivalenceCluster] = []
    for members in buckets.values():
        sorted_members = tuple(sorted(set(members)))
        representative = min(sorted_members, key=rep_sort_key)
        active_members = tuple(
            m for m in sorted_members if (m in parts and parts[m].lifecycle_status == "ACTIVE")
        )
        clusters.append(
            EquivalenceCluster(
                canonical_representative=representative,
                members=sorted_members,
                active_members=active_members,
                cluster_size=len(sorted_members),
            )
        )

    clusters.sort(key=lambda c: c.canonical_representative)
    return clusters
