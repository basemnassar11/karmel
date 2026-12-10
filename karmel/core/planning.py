"""Removal planning: ask the Source's own resolver, then build the Preview."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.core.leftovers import find_leftover_user_data
from karmel.core.model import InstalledItem, Preview, RemovalMode


def plan_removal(
    backend: SourceBackend,
    item: InstalledItem,
    mode: RemovalMode,
    keep: frozenset[str] = frozenset(),
    progress: ProgressFn | None = None,
    cancelled: CancelledFn | None = None,
    inventory: Iterable[InstalledItem] = (),
    home: Path | None = None,
) -> Preview:
    """Simulate removing item; `keep` names the Orphaned Dependencies the user unticked.

    Changes nothing. Re-plan with a new `keep` on every tick change.
    With a home folder, the Preview also offers the item's Leftover User Data (read-only);
    `inventory` is every Installed Item, so a folder two items claim is not offered.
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
        leftover_user_data=(
            find_leftover_user_data(item, inventory, home, mode) if home else ()),
    )
