"""Measuring space freed: the one function every step uses, so every affected filesystem counts.

A step's space freed is the change in free bytes on the filesystems it touches, each counted once
(`/usr` and `/var` may be one filesystem or two). The figure is measured, so it can be negative
when other programs wrote meanwhile; callers decide whether to keep it.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable
from pathlib import Path

APT_DIRS = ("usr", "var")
SNAP_DIRS = ("var/lib/snapd", "snap")


def free_space(paths: Iterable[Path], fallback: Path = Path("/")) -> int:
    """Free bytes on the filesystems holding these paths (a path that does not exist is skipped).
    With none that exist, the fallback's filesystem."""
    free: dict[int, int] = {}
    for path in paths:
        try:
            free[os.stat(path).st_dev] = shutil.disk_usage(path).free
        except OSError:
            continue
    return sum(free.values()) if free else shutil.disk_usage(fallback).free


def under(root: Path, subdirs: Iterable[str]) -> list[Path]:
    return [root / sub for sub in subdirs]
