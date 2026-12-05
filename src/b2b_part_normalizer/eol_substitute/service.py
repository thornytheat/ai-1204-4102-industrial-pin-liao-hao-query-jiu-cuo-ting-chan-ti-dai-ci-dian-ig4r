"""Service facade for Module M4: EOL substitution and equivalence cluster analysis."""

from __future__ import annotations

from b2b_part_normalizer.alias_snapshot.service import AliasSnapshotService
from b2b_part_normalizer.core.catalog_store import InvalidRequestError
from b2b_part_normalizer.eol_substitute.contracts import (
    EolGraphSummary,
    EquivalenceCluster,
    SubstitutionResolution,
)
from b2b_part_normalizer.eol_substitute.substitution_graph import (
    detect_all_eol_cycles,
    merge_equivalence_clusters,
    resolve_eol_chain,
)


class EolSubstituteService:
    """Resolves end-of-life replacement chains and equivalence clusters against active snapshots."""

    def __init__(self, snapshot_service: AliasSnapshotService) -> None:
        self._snapshots = snapshot_service

    def resolve_substitution(
        self,
        sku: str,
        *,
        snapshot_id: str | None = None,
        max_hops: int = 16,
    ) -> SubstitutionResolution:
        """Resolve an input canonical SKU to its active successor in the selected snapshot."""
        if not isinstance(sku, str) or not sku.strip():
            raise InvalidRequestError("sku must be a non-empty string")
        manifest = (
            self._snapshots.get_snapshot(snapshot_id)
            if snapshot_id
            else self._snapshots.get_active_snapshot()
        )
        parts = self._snapshots.get_parts_map(manifest.snapshot_id)
        eol_links = self._snapshots.get_eol_links(manifest.snapshot_id)
        return resolve_eol_chain(
            start_sku=sku,
            parts=parts,
            eol_links=eol_links,
            snapshot_id=manifest.snapshot_id,
            snapshot_hash=manifest.snapshot_hash,
            max_hops=max_hops,
        )

    def build_equivalence_clusters(
        self,
        *,
        snapshot_id: str | None = None,
        extra_pairs: list[tuple[str, str]] | None = None,
    ) -> list[EquivalenceCluster]:
        """Compute order-independent equivalence clusters from snapshot aliases and extra pairs."""
        manifest = (
            self._snapshots.get_snapshot(snapshot_id)
            if snapshot_id
            else self._snapshots.get_active_snapshot()
        )
        parts = self._snapshots.get_parts_map(manifest.snapshot_id)
        aliases = self._snapshots.get_aliases(manifest.snapshot_id)
        return merge_equivalence_clusters(parts, aliases, equivalence_pairs=extra_pairs)

    def audit_graph_health(self, *, snapshot_id: str | None = None) -> EolGraphSummary:
        """Inspect the snapshot EOL graph for directed cycles and cluster cardinality."""
        manifest = (
            self._snapshots.get_snapshot(snapshot_id)
            if snapshot_id
            else self._snapshots.get_active_snapshot()
        )
        parts = self._snapshots.get_parts_map(manifest.snapshot_id)
        eol_links = self._snapshots.get_eol_links(manifest.snapshot_id)
        aliases = self._snapshots.get_aliases(manifest.snapshot_id)
        cycles = detect_all_eol_cycles(eol_links, parts)
        clusters = merge_equivalence_clusters(parts, aliases)
        nodes = set(parts.keys()) | {lk.source_sku for lk in eol_links} | {lk.target_sku for lk in eol_links}
        return EolGraphSummary(
            snapshot_id=manifest.snapshot_id,
            snapshot_hash=manifest.snapshot_hash,
            total_nodes=len(nodes),
            total_edges=len(eol_links),
            cycle_count=len(cycles),
            cycles=tuple(cycles),
            cluster_count=len(clusters),
        )
