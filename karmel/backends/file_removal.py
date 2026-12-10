"""Plan removing a file-based item (AppImage, Manual Install): files only, nothing is changed.

Shared by the AppImage and Manual Install backends. Every path is a real path (under the
fixture root in tests); `logical` turns one into the path the machine sees. Bundled
uninstall scripts are never looked for, offered or run: a directory goes as one piece.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from karmel.backends.desktop_entry import exec_program, read_entry
from karmel.backends.filefacts import path_size
from karmel.core.model import FileRemoval, Simulation

_ICON_SUFFIXES = (".png", ".svg", ".svgz", ".xpm")


class FilePlanner:
    """Knows where launchers, autostart entries and icons live on one machine."""

    def __init__(self, root: Path, home: Path, owned: Callable[[Path], bool] = lambda p: False):
        self.root, self.home, self._owned = root, home, owned
        self.launcher_dirs = (
            root / "usr/share/applications",
            root / "usr/local/share/applications",
            home / ".local/share/applications",
        )
        self.autostart_dirs = (root / "etc/xdg/autostart", home / ".config/autostart")
        # Icons are only ever removed from folders no package writes to.
        self.icon_dirs = (
            home / ".local/share/icons", home / ".local/share/pixmaps",
            root / "usr/local/share/icons", root / "usr/local/share/pixmaps",
        )

    def removal(self, path: Path) -> FileRemoval:
        return FileRemoval(path, path_size(path), to_trash=self._in_home(path))

    def plan(
        self,
        item_files: list[Path],
        starts_item: Callable[[str], bool],
        *,
        home_only: bool = False,
    ) -> Simulation:
        """Remove item_files; also the launchers and autostart entries whose program
        starts_item says is the item, and their icons if no remaining launcher names them."""
        folders = self.launcher_dirs[2:] + self.autostart_dirs[1:] if home_only else (
            self.launcher_dirs + self.autostart_dirs)
        matched = [
            f for f, entry in self._entries(folders)
            if f not in item_files and not self._owned(f) and starts_item(exec_program(entry) or "")
        ]
        going = {*item_files, *matched}
        named = {e["Icon"] for f, e in self._entries(self.launcher_dirs + self.autostart_dirs)
                 if f not in going and e.get("Icon")}
        icons = sorted({
            icon for f in (*item_files, *matched) if f.suffix == ".desktop"
            for icon in self._icon_files((read_entry(f) or {}).get("Icon", ""))
            if not ({icon.stem, str(icon)} & named)
        })
        files = tuple(self.removal(p) for p in item_files)
        cleanup = tuple(self.removal(p) for p in (*matched, *icons))
        return Simulation(
            space_freed=sum(r.size for r in (*files, *cleanup)),
            files=files, cleanup_files=cleanup, refresh_caches=True,
        )

    def _entries(self, folders) -> list[tuple[Path, dict[str, str]]]:
        found = []
        for folder in folders:
            for f in sorted(folder.glob("*.desktop")) if folder.is_dir() else ():
                entry = read_entry(f) if f.is_file() and not f.is_symlink() else None
                if entry is not None:
                    found.append((f, entry))
        return found

    def _icon_files(self, icon: str) -> list[Path]:
        """The files a launcher's Icon= value names, inside the icon folders only."""
        if not icon:
            return []
        if icon.startswith("/"):
            return [Path(icon)] if self._is_icon_file(Path(icon)) else []
        return [
            f for d in self.icon_dirs if d.is_dir() for f in d.rglob("*")
            if f.stem == icon and self._is_icon_file(f)
        ]

    def _is_icon_file(self, f: Path) -> bool:
        return (f.suffix in _ICON_SUFFIXES and f.is_file() and not f.is_symlink()
                and any(d in f.parents for d in self.icon_dirs))

    def _in_home(self, path: Path) -> bool:
        return self.home in path.parents or path == self.home
