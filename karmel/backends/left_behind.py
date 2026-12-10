"""Find Left-behind Entries: dangling service links, autostart entries and file associations.

Read-only. `root` is "/" on a real machine (a fixture dir in tests); `home` is the
user's home folder, or None to scan system locations only. Never selected: a mask
(link to /dev/null), anything a package owns (dpkg .list files, deb-systemd-helper state).
"""

from __future__ import annotations

import configparser
import os
from collections.abc import Iterator
from pathlib import Path

from karmel.backends.desktop_entry import exec_program, read_entry
from karmel.backends.footprint import Footprint
from karmel.core.model import LeftBehindEntry, LeftBehindKind

_UNIT_DIRS = ("etc/systemd/system", "usr/lib/systemd/system", "lib/systemd/system")
_WANTS_SUFFIXES = (".wants", ".requires", ".upholds")
_BIN_DIRS = ("usr/local/sbin", "usr/local/bin", "usr/sbin", "usr/bin", "sbin", "bin", "snap/bin")
_LAUNCHER_DIRS = (
    "usr/share/applications", "usr/local/share/applications", "var/lib/snapd/desktop/applications",
    "var/lib/flatpak/exports/share/applications",
)
_OWNED_PREFIXES = ("/etc/systemd/", "/etc/xdg/")
_MIME_GROUPS = ("Added Associations", "Default Applications")
_DSH_ENABLED = "var/lib/systemd/deb-systemd-helper-enabled"


def find_left_behind(root: Path, home: Path | None, gone: Footprint | None = None) -> tuple[LeftBehindEntry, ...]:
    """The dangling entries now; with `gone`, those that would dangle if that Footprint's files (and
    launchers) were removed: what a Removal is going to leave behind."""
    scan = _Scan(root, home, gone)
    return (*scan.systemd_links(), *scan.autostart(), *scan.mime_associations())


class _Scan:
    def __init__(self, root: Path, home: Path | None, gone: Footprint | None = None):
        self.root = root
        self.home = home
        self.gone = gone
        self.owned = self._dpkg_owned()
        self._launchers: set[str] | None = None

    # -- helpers ------------------------------------------------------------------

    def _dpkg_owned(self) -> set[str]:
        owned: set[str] = set()
        for listing in (self.root / "var/lib/dpkg/info").glob("*.list"):
            try:
                lines = listing.read_text(errors="replace").splitlines()
            except OSError:
                continue
            owned.update(line for line in lines if line.startswith(_OWNED_PREFIXES))
        return owned

    def _logical(self, path: Path) -> str:
        try:
            return "/" + str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    def _resolve(self, link: Path) -> Path | None:
        """Follow symlinks inside the root. None if the chain ends at /dev/null or loops."""
        for _ in range(20):
            if not link.is_symlink():
                return link
            target = os.readlink(link)
            if target == "/dev/null":
                return None
            link = self.root / target.lstrip("/") if target.startswith("/") else link.parent / target
        return None

    def _masked(self, link: Path) -> bool:
        return link.is_symlink() and self._resolve(link) is None

    def _exists(self, path: Path) -> bool:
        resolved = self._resolve(path)
        if resolved is None or not resolved.exists():
            return False
        return not (self.gone and (self.gone.has(self._logical(path)) or self.gone.has(self._logical(resolved))))

    def _package_owned(self, path: Path) -> bool:
        logical = self._logical(path)
        if logical in self.owned:
            return True
        prefix = "/etc/systemd/system/"
        # deb-systemd-helper keeps its own record of links its maintainer scripts made;
        # they are in no dpkg .list file.
        return logical.startswith(prefix) and os.path.lexists(
            self.root / _DSH_ENABLED / logical[len(prefix):])

    # -- systemd -------------------------------------------------------------------

    def systemd_links(self) -> Iterator[LeftBehindEntry]:
        bases = [self.root / "etc/systemd/system"]
        if self.home:
            bases.append(self.home / ".config/systemd/user")
        for base in bases:
            for entry in _children(base):
                if entry.is_dir() and not entry.is_symlink() and entry.name.endswith(_WANTS_SUFFIXES):
                    for link in _children(entry):
                        if self._dangling_wants(link, base):
                            yield LeftBehindEntry(LeftBehindKind.SYSTEMD_LINK, link)
                elif self._dangling(entry):
                    yield LeftBehindEntry(LeftBehindKind.SYSTEMD_LINK, entry)

    def _dangling(self, link: Path) -> bool:
        return (link.is_symlink() and not self._masked(link) and not self._exists(link)
                and not self._package_owned(link))

    def _dangling_wants(self, link: Path, base: Path) -> bool:
        # Dangling target, and no unit of that name anywhere: systemd finds units by name.
        return self._dangling(link) and not any(
            self._exists(d / link.name) for d in (base, *(self.root / u for u in _UNIT_DIRS)))

    # -- autostart -------------------------------------------------------------------

    def autostart(self) -> Iterator[LeftBehindEntry]:
        dirs = [self.root / "etc/xdg/autostart"]
        if self.home:
            dirs.append(self.home / ".config/autostart")
        for d in dirs:
            for f in _children(d):
                if f.suffix == ".desktop" and not self._package_owned(f) and self._program_missing(f):
                    yield LeftBehindEntry(LeftBehindKind.AUTOSTART, f)

    def _program_missing(self, f: Path) -> bool:
        if f.is_symlink() and not self._exists(f):
            return True
        entry = read_entry(f)
        if entry is None:
            return False
        programs = [p for p in (exec_program(entry), entry.get("TryExec")) if p]
        return bool(programs) and not any(self._program_exists(p) for p in programs)

    def _program_exists(self, program: str) -> bool:
        if program.startswith("/"):
            return self._exists(self.root / program.lstrip("/"))
        bins = [self.root / d for d in _BIN_DIRS]
        if self.home:
            bins.append(self.home / ".local/bin")
        return any(self._exists(b / program) for b in bins)

    # -- mimeapps.list ------------------------------------------------------------------

    def mime_associations(self) -> Iterator[LeftBehindEntry]:
        files = _children(self.root / "etc/xdg")
        if self.home:
            files += _children(self.home / ".config") + _children(self.home / ".local/share/applications")
        for f in files:
            if f.name.endswith("mimeapps.list") and not self._package_owned(f):
                yield from self._missing_launchers_in(f)

    def _missing_launchers_in(self, f: Path) -> Iterator[LeftBehindEntry]:
        parser = configparser.RawConfigParser(delimiters=("=",), strict=False, interpolation=None)
        parser.optionxform = str  # mime types are case-sensitive keys
        try:
            parser.read(f, encoding="utf-8")
        except (OSError, configparser.Error, UnicodeDecodeError):
            return
        for group in _MIME_GROUPS:
            for mime, value in parser.items(group) if parser.has_section(group) else ():
                for desktop_id in filter(None, value.split(";")):
                    if desktop_id not in self._launcher_ids() or (self.gone and self.gone.has_launcher(desktop_id)):
                        yield LeftBehindEntry(LeftBehindKind.MIME_ASSOCIATION, f, f"{mime}: {desktop_id}")

    def _launcher_ids(self) -> set[str]:
        """Desktop file IDs: a launcher in a subfolder gets its slashes turned into dashes."""
        if self._launchers is None:
            dirs = [self.root / d for d in _LAUNCHER_DIRS]
            if self.home:
                dirs += [self.home / ".local/share/applications",
                         self.home / ".local/share/flatpak/exports/share/applications"]
            self._launchers = {
                str(f.relative_to(d)).replace("/", "-") for d in dirs for f in d.rglob("*.desktop")
                if not (self.gone and self.gone.has(self._logical(f)))
            }
        return self._launchers


def _children(folder: Path) -> list[Path]:
    try:
        return sorted(folder.iterdir())
    except OSError:
        return []
