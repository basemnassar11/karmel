"""Manual Install Source backend: software no package manager owns.

Directories directly in /opt, software in /usr/local, and launchers in the
system or user launcher directories that no deb owns.
"""

from __future__ import annotations

import os
from pathlib import Path

from karmel.backends.appimage import is_appimage
from karmel.backends.base import CancelledFn, ProgressFn, ScanCancelled, SourceBackend
from karmel.backends.desktop_entry import exec_program, is_visible, read_entry
from karmel.backends.filefacts import path_size, read_file_facts
from karmel.backends.privileges import combine, shipped_inside, started_by
from karmel.backends.file_removal import FilePlanner
from karmel.core.model import InstalledItem, ShippedPrivileges, Simulation, Source
from karmel.i18n import _

# Under /usr/local: files in these are tools; any other directory not listed
# in _USR_LOCAL_STANDARD (such as /usr/local/go) is a whole installed program.
_USR_LOCAL_BIN_DIRS = ("bin", "sbin", "games")
_USR_LOCAL_STANDARD = {"bin", "sbin", "games", "lib", "libexec", "share", "etc",
                       "include", "src", "man"}
_DPKG_PREFIXES = ("/usr/share/applications/", "/etc/xdg/autostart/", "/usr/local/", "/opt/")


class ManualInstallBackend(SourceBackend):
    source = Source.MANUAL

    def __init__(self, root: str | Path = "/", home: str | Path | None = None):
        # root is "/" on a real machine; tests pass a fixture filesystem tree.
        self._root = Path(root)
        self._home = Path(home) if home else Path.home()

    def is_available(self) -> bool:
        return self._root.is_dir()

    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        owned = self._package_owned()
        launchers = self._launchers()
        programs = [
            (p, is_visible(e)) for _, e in launchers if (p := exec_program(e))
        ]
        candidates = (
            [(d.name, d, _launched_from(d, programs), {}) for d in self._opt_dirs(owned)]
            + [(p.name, p, False, {}) for p in self._usr_local(owned)]
            + [
                (path.stem, path, is_visible(entry), entry)
                for path, entry in launchers
                if self._logical(path) not in owned and not _launches_appimage(entry)
            ]
        )
        items = []
        for done, (name, path, visible, entry) in enumerate(candidates):
            if cancelled and cancelled():
                raise ScanCancelled
            st = path.lstat()
            items.append(
                InstalledItem(
                    name=name,
                    version="",
                    source=Source.MANUAL,
                    installed_size=path_size(path, st),
                    explicitly_installed=True,
                    has_visible_launcher=visible,
                    launcher_ids=(name,) if entry else (),
                    wm_classes=(entry["StartupWMClass"],) if entry.get("StartupWMClass") else (),
                    file_facts=read_file_facts(path, st),
                    privileges=ShippedPrivileges() if entry else self._privileges(path),  # a launcher ships nothing
                )
            )
            if progress:
                progress(done + 1, len(candidates))
        return items

    def _privileges(self, path: Path) -> ShippedPrivileges:
        return combine(
            ShippedPrivileges(setuid_files=shipped_inside(self._root, path)),
            started_by(self._root, self._home, self._logical(path)),
        )

    def _opt_dirs(self, owned: set[str]) -> list[Path]:
        return [
            d for d in _subdirs(self._root / "opt") if self._logical(d) not in owned
        ]

    def _usr_local(self, owned: set[str]) -> list[Path]:
        base = self._root / "usr/local"
        found = [f for sub in _USR_LOCAL_BIN_DIRS for f in _regular_files(base / sub)]
        found += [d for d in _subdirs(base) if d.name not in _USR_LOCAL_STANDARD]
        return [p for p in found if self._logical(p) not in owned]

    def _launchers(self) -> list[tuple[Path, dict[str, str]]]:
        dirs = [
            self._root / "usr/share/applications",
            self._root / "usr/local/share/applications",
            self._home / ".local/share/applications",
        ]
        found = []
        for d in dirs:
            for f in _regular_files(d):
                entry = read_entry(f) if f.suffix == ".desktop" else None
                if entry is not None:
                    found.append((f, entry))
        return found

    def _logical(self, path: Path) -> str:
        """The path as the machine sees it (without the fixture root)."""
        try:
            return "/" + str(path.relative_to(self._root))
        except ValueError:
            return str(path)

    def _package_owned(self) -> set[str]:
        return package_owned(self._root)

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None) -> Simulation:
        """/opt/<dir> goes as one directory, an unowned launcher by itself; /usr/local never.

        The mode changes nothing here. A bundled uninstall script is not looked for.
        """
        owned = self._package_owned()
        planner = FilePlanner(self._root, self._home, lambda p: self._logical(p) in owned)
        path = Path(item.file_facts.path)
        if path.parent in planner.launcher_dirs and path.suffix == ".desktop":
            return planner.plan([path], lambda program: False)
        if path.parent == self._root / "opt" and path.is_dir() and not path.is_symlink():
            logical = self._logical(path)
            return planner.plan(
                [path], lambda program: program == logical or program.startswith(logical + "/"))
        return Simulation(cannot_remove=_("Can't be removed safely: no record of what it installed"))

    def execute(self, item: InstalledItem):
        raise NotImplementedError("Manual Install execution arrives with the Removal ticket")


def package_owned(root: Path) -> set[str]:
    """Paths of interest that a deb owns, from dpkg's info/*.list files (logical paths).

    For /opt only the top directory is kept: /opt/<x> is owned if any file below it is.
    The helper asks this again before it deletes anything as root.
    """
    owned: set[str] = set()
    for listing in (root / "var/lib/dpkg/info").glob("*.list"):
        try:
            lines = listing.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith(_DPKG_PREFIXES):
                owned.add("/".join(line.split("/")[:3]) if line.startswith("/opt/") else line)
    return owned


def _subdirs(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as it:
            return sorted(
                Path(e.path) for e in it if e.is_dir(follow_symlinks=False)
            )
    except OSError:
        return []


def _regular_files(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as it:
            return sorted(
                Path(e.path) for e in it if e.is_file(follow_symlinks=False)
            )
    except OSError:
        return []


def _launched_from(directory: Path, programs: list[tuple[str, bool]]) -> bool:
    """True if a visible launcher starts a program inside /opt/<directory>."""
    prefix = f"/opt/{directory.name}/"
    return any(visible and program.startswith(prefix) for program, visible in programs)


def _launches_appimage(entry: dict[str, str]) -> bool:
    program = exec_program(entry)
    return bool(program) and Path(program).is_file() and is_appimage(Path(program))
