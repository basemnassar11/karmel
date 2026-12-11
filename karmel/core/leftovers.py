"""Leftover User Data: folders in the user's home that belong to exactly one item."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from karmel.backends.userdata import data_folders, folder_size
from karmel.core.model import InstalledItem, LeftoverEntry, RemovalMode, item_identity


def _names(item: InstalledItem) -> set[str]:
    return {item.name, *item.launcher_ids, *item.wm_classes}


def find_leftover_user_data(
    item: InstalledItem,
    inventory: Iterable[InstalledItem],
    home: Path,
    mode: RemovalMode,
) -> tuple[LeftoverEntry, ...]:
    """Folders under home named exactly like the item, its launcher ID or window class."""
    return find_leftover_user_data_many((item,), inventory, home, mode)


def find_leftover_user_data_many(
    items: Sequence[InstalledItem],
    inventory: Iterable[InstalledItem],
    home: Path,
    mode: RemovalMode,
) -> tuple[LeftoverEntry, ...]:
    """Folders under home named like any item in `items`, its launcher ID or window class.

    A folder whose name any remaining Installed Item (outside `items`) also claims is never
    offered. Ticked only under "Remove completely". Read-only.
    """
    mine = set().union(*(_names(i) for i in items)) if items else set()
    removing = {item_identity(i) for i in items}
    claimed = set().union(*(_names(o) for o in inventory if item_identity(o) not in removing))
    return tuple(
        LeftoverEntry(path, folder_size(path), ticked=mode is RemovalMode.REMOVE_COMPLETELY)
        for name, paths in sorted(data_folders(home).items())
        if name in mine and name not in claimed
        for path in sorted(paths)
    )
