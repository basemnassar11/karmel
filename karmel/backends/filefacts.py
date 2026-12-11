"""Read the file facts the trust rules need from a path (no following of symlinks)."""

from __future__ import annotations

import os
import pwd
import stat
from pathlib import Path

from karmel.core.model import FileFacts


def read_file_facts(path: Path, st: os.stat_result | None = None) -> FileFacts:
    st = st or path.lstat()
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        owner = str(st.st_uid)
    regular = stat.S_ISREG(st.st_mode)
    return FileFacts(
        path=str(path),
        owner=owner,
        world_writable=bool(st.st_mode & stat.S_IWOTH),
        setuid=regular and bool(st.st_mode & stat.S_ISUID),
        setgid=regular and bool(st.st_mode & stat.S_ISGID),
    )


def path_size(path: Path, st: os.stat_result | None = None) -> int:
    """Bytes in a file, or in everything under a directory (symlinks not followed)."""
    st = st or path.lstat()
    if not path.is_dir() or path.is_symlink():
        return st.st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):  # os.walk does not follow symlinked dirs
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total
