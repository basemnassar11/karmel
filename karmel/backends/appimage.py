"""AppImage Source backend: finds AppImage files by their magic bytes."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path

from karmel.backends.base import CancelledFn, ProgressFn, ScanCancelled, SourceBackend
from karmel.backends.filefacts import read_file_facts
from karmel.backends.privileges import started_by
from karmel.backends.file_removal import FilePlanner
from karmel.core.model import InstalledItem, Simulation, Source

# Folders under home that are always scanned; the user adds more in preferences.
DEFAULT_FOLDERS = ("Applications", "Downloads", ".local/bin")


def is_appimage(path: Path) -> bool:
    """ELF magic, then "AI" and the type (1 or 2) at offset 8 (AppImage spec)."""
    try:
        with open(path, "rb") as f:
            head = f.read(11)
    except OSError:
        return False
    return head[:4] == b"\x7fELF" and head[8:10] == b"AI" and head[10:11] in (b"\x01", b"\x02")


class AppImageBackend(SourceBackend):
    source = Source.APPIMAGE

    def __init__(
        self,
        home: str | Path | None = None,
        extra_folders: Callable[[], Iterable[Path]] = lambda: (),
        root: str | Path = "/",  # tests pass a fixture tree, for the system service folders
    ):
        self._home = Path(home) if home else Path.home()
        self._root = Path(root)
        self._extra_folders = extra_folders

    def is_available(self) -> bool:
        return self._home.is_dir()

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        # ponytail: direct children only, symlinks skipped; recurse if users bury AppImages deeper.
        folders = [self._home / f for f in DEFAULT_FOLDERS] + [Path(f) for f in self._extra_folders()]
        items, seen = [], set()
        for done, folder in enumerate(folders):
            for entry in _regular_files(folder):
                if cancelled and cancelled():
                    raise ScanCancelled
                path = Path(entry.path)
                if path in seen or not is_appimage(path):
                    continue
                seen.add(path)
                st = entry.stat(follow_symlinks=False)
                items.append(
                    InstalledItem(
                        name=item_name(path),
                        version="",
                        source=Source.APPIMAGE,
                        installed_size=st.st_size,
                        explicitly_installed=True,
                        file_facts=read_file_facts(path, st),
                        privileges=started_by(self._root, self._home, str(path)),
                    )
                )
            if progress:
                progress(done + 1, len(folders))
        return items

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None) -> Simulation:
        # The mode changes nothing here: it only picks which Leftover User Data is pre-ticked.
        path = str(item.file_facts.path)
        return FilePlanner(self._root, self._home).plan(
            [Path(path)], lambda program: program == path, home_only=True)

    def execute(self, item: InstalledItem):
        raise NotImplementedError("AppImage execution arrives with the Removal ticket")


def _regular_files(folder: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as it:
            return sorted(
                (e for e in it if e.is_file(follow_symlinks=False)), key=lambda e: e.name
            )
    except OSError:
        return []


def item_name(path: Path) -> str:
    return path.name[: -len(".AppImage")] if path.name.lower().endswith(".appimage") else path.name
