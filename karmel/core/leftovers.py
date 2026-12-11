"""Leftover User Data: folders in the user's home that belong to exactly one item."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from karmel.backends.userdata import data_folders, folder_size
from karmel.core.model import InstalledItem, LeftoverEntry, RemovalMode


def _names(item: InstalledItem) -> set[str]:
    return {item.name, *item.launcher_ids, *item.wm_classes}


def find_leftover_user_data(
    item: InstalledItem,
    inventory: Iterable[InstalledItem],
    home: Path,
    mode: RemovalMode,
) -> tuple[LeftoverEntry, ...]:
    """Folders under home named exactly like the item, its launcher ID or window class.

    A folder whose name any other Installed Item also claims is never offered.
    Ticked only under "Remove completely". Read-only.
    """
    mine = _names(item)
    claimed = set().union(*(_names(o) for o in inventory if (o.source, o.name) != (item.source, item.name)))
    return tuple(
        LeftoverEntry(path, folder_size(path), ticked=mode is RemovalMode.REMOVE_COMPLETELY)
        for name, paths in sorted(data_folders(home).items())
        if name in mine and name not in claimed
        for path in sorted(paths)
    )
