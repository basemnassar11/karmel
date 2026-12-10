"""Removal planning: ask the Source's own resolver, then build the Preview."""

from __future__ import annotations

from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.core.model import InstalledItem, Preview, RemovalMode


def plan_removal(
    backend: SourceBackend,
    item: InstalledItem,
    mode: RemovalMode,
    keep: frozenset[str] = frozenset(),
    progress: ProgressFn | None = None,
    cancelled: CancelledFn | None = None,
) -> Preview:
    """Simulate removing item; `keep` names the Orphaned Dependencies the user unticked.

    Changes nothing. Re-plan with a new `keep` on every tick change.
    Raises SimulationCancelled when cancelled() turns true.
    """
    sim = backend.simulate(item, mode, keep, progress, cancelled)
    return Preview(
        item=item,
        mode=mode,
        orphaned_dependencies=sim.orphaned_dependencies,
        kept_dependencies=sim.kept_dependencies,
        dependent_items=sim.dependent_items,
        space_freed=sim.space_freed,
    )
