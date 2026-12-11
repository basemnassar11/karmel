"""A Footprint: what a removed item owns, so the Preview can tell which Left-behind Entries its Removal
will leave dangling (`find_left_behind(..., gone=footprint)`).

Read-only. The paths come from dpkg's `.list` files, a snap's well-known locations, a Flatpak's
exports, or an AppImage's or Manual Install's own path.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_USR_MERGED = re.compile(r"^/usr(?=/(?:s?bin|lib\d*)/)")


@dataclass(frozen=True)
class Footprint:
    """The paths (and path prefixes) the item's files live at, and its launcher ids."""

    paths: frozenset[str] = frozenset()
    prefixes: tuple[str, ...] = ()
    launcher_ids: frozenset[str] = frozenset()
    launcher_prefixes: tuple[str, ...] = ()  # a snap's launchers are "<snap>_<app>"

    def has(self, logical: str) -> bool:
        logical = canon(logical)
        return logical in self.paths or logical.startswith(self.prefixes)

    def has_launcher(self, desktop_id: str) -> bool:
        """`desktop_id` as mimeapps.list spells it, with its ".desktop"."""
        return desktop_id.removesuffix(".desktop") in self.launcher_ids or desktop_id.startswith(self.launcher_prefixes)

    def __or__(self, other: Footprint) -> Footprint:
        return Footprint(self.paths | other.paths, self.prefixes + other.prefixes,
                         self.launcher_ids | other.launcher_ids, self.launcher_prefixes + other.launcher_prefixes)


def canon(path: str) -> str:
    """Same path whether it is spelled /bin/x or /usr/bin/x (merged /usr)."""
    return _USR_MERGED.sub("", posixpath.normpath(path))


def apt_footprint(root: Path, name: str, launcher_ids: Iterable[str]) -> Footprint:
    """The files dpkg lists for the package."""
    info = root / "var/lib/dpkg/info"
    lines: list[str] = []
    for listing in (info / f"{name}.list", *info.glob(f"{name}:*.list")):
        try:
            lines += listing.read_text(errors="replace").splitlines()
        except OSError:
            continue
    return Footprint(frozenset(canon(p) for p in lines if p.startswith("/")), (), frozenset(launcher_ids))


def snap_footprint(name: str, launcher_ids: Iterable[str]) -> Footprint:
    return Footprint(frozenset({f"/snap/bin/{name}"}),
                     (f"/snap/{name}/", f"/snap/bin/{name}.", f"/var/lib/snapd/snaps/{name}_"),
                     frozenset(launcher_ids), (f"{name}_",))


def flatpak_footprint(app_id: str, home: Path) -> Footprint:
    """A Flatpak app's own files, in the system installation and in the user's."""
    bins = (f"/var/lib/flatpak/exports/bin/{app_id}", f"{home}/.local/share/flatpak/exports/bin/{app_id}")
    return Footprint(frozenset(bins), (f"/var/lib/flatpak/app/{app_id}/", f"{home}/.local/share/flatpak/app/{app_id}/"),
                     frozenset({app_id}))


def file_footprint(main: Path, launcher_ids: Iterable[str]) -> Footprint:
    """An AppImage file or a Manual Install folder, and the launchers removed with it."""
    return Footprint(frozenset({canon(str(main))}), (f"{canon(str(main))}/",), frozenset(launcher_ids))
