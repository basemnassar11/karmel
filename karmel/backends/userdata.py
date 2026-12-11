"""Read the current user's per-app data folders (read-only)."""

from __future__ import annotations

import os
from pathlib import Path

# Folders under home whose direct children are one app's data.
DATA_ROOTS = ("snap", ".var/app", ".config", ".cache", ".local/share")


def data_folders(home: Path) -> dict[str, list[Path]]:
    """Real directories (not symlinks) directly inside DATA_ROOTS, by folder name."""
    found: dict[str, list[Path]] = {}
    for root in DATA_ROOTS:
        try:
            with os.scandir(home / root) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        found.setdefault(e.name, []).append(Path(e.path))
        except OSError:
            continue
    return found


def folder_size(path: Path) -> int:
    """Bytes in the regular files below path; symlinked folders are not followed."""
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total
