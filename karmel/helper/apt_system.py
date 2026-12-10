"""What the helper does to the APT system, apart from reading it.

AptSystem changes the real machine (python-apt commit, `apt-mark manual`) and runs
only as root under pkexec. FixtureSystem, for tests, makes the same changes to a
fixture APT root's files instead. Reading (simulate, installed names) is the same
code for both: AptBackend on the system's root.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import apt
import apt_pkg
from apt.progress.base import InstallProgress

from karmel.backends.apt import AptBackend
from karmel.backends.apt_repair import mark_fix, open_cache

APT_MARK = "/usr/bin/apt-mark"
APT_GET = "/usr/bin/apt-get"
DPKG = "/usr/bin/dpkg"


class LockBusy(Exception):
    """Another program holds the package lock; nothing was changed."""


class NotStarted(Exception):
    """The removal did not start, so the packages were not touched."""


def is_lock_error(error: Exception) -> bool:
    text = str(error)
    return "Could not get lock" in text or "held by process" in text or "locked by another process" in text


class AptSystem:
    """The real machine. Never constructed outside the helper running as root."""

    def __init__(self, root: str | Path = "/"):
        self.root = Path(root)

    def probe_lock(self) -> None:
        """Fail early, before anything changes, if the package lock is taken."""
        apt_pkg.init()
        try:
            apt_pkg.pkgsystem_lock()
            apt_pkg.pkgsystem_unlock()
        except (apt_pkg.Error, apt.cache.LockFailedException) as error:
            if is_lock_error(error):
                raise LockBusy(str(error)) from None
            raise

    def mark_manual(self, names: list[str]) -> None:
        """Persist "Explicitly Installed". python-apt has no call that saves it without
        a commit, so use apt-mark, with an argument list (no shell) and validated names."""
        subprocess.run([APT_MARK, "manual", *names], check=True, capture_output=True,
                       timeout=120, stdin=subprocess.DEVNULL)

    def marked_for_removal(self, name: str, purge: bool) -> tuple[apt.Cache, set[str]]:
        """A fresh cache with name and everything it takes along marked for removal."""
        real = str(self.root) == "/"
        cache = apt.Cache() if real else apt.Cache(rootdir=str(self.root), memonly=True)
        unused_before = {p.name for p in cache if p.is_installed and p.is_auto_removable}
        AptBackend.removal_set(cache, name, purge, unused_before)
        return cache, {p.name for p in cache.get_changes() if p.marked_delete}

    def remove(self, name: str, purge: bool, expected: set[str],
               progress: Callable[[int, int], None]) -> None:
        """Remove exactly the previewed set. Raises NotStarted if the marks differ."""
        cache, marked = self.marked_for_removal(name, purge)
        if marked != expected:
            raise NotStarted("The packages to remove changed while starting.")
        try:
            cache.commit(install_progress=_Progress(progress))
        except (apt_pkg.Error, apt.cache.LockFailedException) as error:
            if is_lock_error(error):
                raise LockBusy(str(error)) from None
            raise

    def configure_pending(self) -> None:
        """Repair, step one: `dpkg --configure -a` finishes what dpkg left half done."""
        # ponytail: no timeout, killing dpkg part way is what this step repairs.
        run = subprocess.run([DPKG, "--configure", "-a"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL)
        if run.returncode:
            detail = run.stderr.strip()[-500:]
            if is_lock_error(RuntimeError(detail)):
                raise LockBusy(detail)
            raise RuntimeError(f"dpkg --configure -a failed: {detail}")

    def marked_fix(self) -> tuple[apt.Cache, dict[str, str], set[str]]:
        """A fresh cache with apt's fix for broken dependencies marked (fix-broken)."""
        cache = open_cache(self.root)
        return cache, *mark_fix(cache)

    def fix_broken(self, installs: set[str], removals: set[str],
                   progress: Callable[[int, int], None]) -> None:
        """Repair, step two: apt's fix-broken, only if it stays within what the Preview showed.
        (Step one may have fixed some of it, so less is fine; more or other is not.)"""
        cache, marked_installs, marked_removals = self.marked_fix()
        if not (set(marked_installs) <= installs and marked_removals <= removals):
            raise NotStarted("What fixing the dependencies would change differs from the Preview.")
        if not (marked_installs or marked_removals):
            return
        try:
            cache.commit(install_progress=_Progress(progress))
        except (apt_pkg.Error, apt.cache.LockFailedException) as error:
            if is_lock_error(error):
                raise LockBusy(str(error)) from None
            raise


    def remove_unused(self, expected: set[str], progress: Callable[[int, int], None]) -> None:
        """Remove exactly these Unused Packages (keeping their configuration, like autoremove)."""
        real = str(self.root) == "/"
        cache = apt.Cache() if real else apt.Cache(rootdir=str(self.root), memonly=True)
        for name in expected:
            cache[name].mark_delete(auto_fix=False, purge=False)
        if {p.name for p in cache.get_changes() if p.marked_delete} != expected:
            raise NotStarted("The packages to remove changed while starting.")
        try:
            cache.commit(install_progress=_Progress(progress))
        except (apt_pkg.Error, apt.cache.LockFailedException) as error:
            if is_lock_error(error):
                raise LockBusy(str(error)) from None
            raise

    def purge_config(self, names: list[str]) -> None:
        """Purge the configuration of packages dpkg already removed. Names come from the
        system's own database; "--" and an argument list (no shell) keep them arguments."""
        subprocess.run([APT_GET, "-y", "purge", "--", *names], check=True, capture_output=True,
                       timeout=600, stdin=subprocess.DEVNULL)

    def clean_cache(self) -> None:
        """Delete the downloaded package files."""
        subprocess.run([APT_GET, "clean"], check=True, capture_output=True,
                       timeout=600, stdin=subprocess.DEVNULL)


class _Progress(InstallProgress):
    def __init__(self, progress: Callable[[int, int], None]):
        super().__init__()
        self._progress = progress

    def status_change(self, pkg, percent, status):
        self._progress(int(percent), 100)


class FixtureSystem(AptSystem):
    """Test mode: the same changes, made to a fixture root's dpkg status files.

    "Remove" leaves the package in the configuration-files state, as dpkg does;
    "Remove completely" deletes it. A file named LOCKED in the root plays a busy lock.
    behaviour injects failures: "does-nothing" (a removal that never took effect) or
    "stops-part-way" (removes the first package, then dies), "dies-mid-package" (dies
    with the first package half-removed, as dpkg killed in the middle of a package does)
    or "hangs" (never finishes), or "unused-fails" (a removal that works, then an
    Unused Packages step that fails).
    """

    def __init__(self, root: str | Path, behaviour: str = ""):
        super().__init__(root)
        self._behaviour = behaviour

    def probe_lock(self) -> None:
        if (self.root / "LOCKED").exists():
            raise LockBusy("Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 1")

    def mark_manual(self, names: list[str]) -> None:
        path = self.root / "var/lib/apt/extended_states"
        kept = [s for s in _stanzas(path) if _field(s, "Package") not in names]
        path.write_text("".join(s + "\n\n" for s in kept))

    def remove(self, name: str, purge: bool, expected: set[str],
               progress: Callable[[int, int], None]) -> None:
        if self._behaviour == "does-nothing":
            return
        if self._behaviour == "hangs":  # for killing the helper mid-removal
            time.sleep(60)
        path = self.root / "var/lib/dpkg/status"
        if self._behaviour in ("stops-part-way", "dies-mid-package"):
            expected = {name}
        out = []
        for stanza in _stanzas(path):
            if _field(stanza, "Package") not in expected:
                out.append(stanza)
            elif self._behaviour == "dies-mid-package":
                out.append(stanza.replace("install ok installed", "deinstall ok half-installed"))
            elif not purge:
                out.append(stanza.replace("install ok installed", "deinstall ok config-files"))
        path.write_text("".join(s + "\n\n" for s in out))
        if self._behaviour in ("stops-part-way", "dies-mid-package"):
            raise RuntimeError("dpkg was interrupted")
        if not purge:
            self._delete_files(name)
        progress(100, 100)

    def _delete_files(self, name: str) -> None:
        """What dpkg does to a removed package's files: delete the ones its .list names, keep
        configuration files, which stay listed (and owned) until purge."""
        info = self.root / "var/lib/dpkg/info"
        def lines(suffix: str) -> list[str]:
            try:
                return (info / f"{name}.{suffix}").read_text().splitlines()
            except OSError:
                return []

        listed, kept = lines("list"), set(lines("conffiles"))
        for line in listed:
            target = self.root / line.lstrip("/")
            if line not in kept and (target.is_symlink() or target.is_file()):
                target.unlink()
        if listed:
            (info / f"{name}.list").write_text("".join(f"{line}\n" for line in listed if line in kept))

    def remove_unused(self, expected: set[str], progress: Callable[[int, int], None]) -> None:
        if self._behaviour == "unused-fails":
            raise RuntimeError("dpkg: error processing package (--remove)")
        self._drop(expected, purge=False)
        progress(100, 100)

    def purge_config(self, names: list[str]) -> None:
        self._drop(set(names), purge=True)

    def clean_cache(self) -> None:
        for deb in (self.root / "var/cache/apt/archives").glob("*.deb"):
            deb.unlink()

    def _drop(self, names: set[str], purge: bool) -> None:
        path = self.root / "var/lib/dpkg/status"
        out = []
        for stanza in _stanzas(path):
            if _field(stanza, "Package") not in names:
                out.append(stanza)
            elif not purge:
                out.append(stanza.replace("install ok installed", "deinstall ok config-files"))
        path.write_text("".join(s + "\n\n" for s in out))

    def configure_pending(self) -> None:
        if self._behaviour == "configure-fails":
            raise RuntimeError("dpkg --configure -a failed: dpkg: error processing package")
        path = self.root / "var/lib/dpkg/status"
        path.write_text(_UNFINISHED.sub(r"\1installed", path.read_text()))

    def fix_broken(self, installs: set[str], removals: set[str],
                   progress: Callable[[int, int], None]) -> None:
        cache, marked_installs, marked_removals = self.marked_fix()
        if not (set(marked_installs) <= installs and marked_removals <= removals):
            raise NotStarted("What fixing the dependencies would change differs from the Preview.")
        path = self.root / "var/lib/dpkg/status"
        out = []
        for stanza in _stanzas(path):
            if _field(stanza, "Package") in marked_removals:  # removed, configuration kept
                stanza = stanza.replace("install ok installed", "deinstall ok config-files")
            out.append(stanza)
        for name in marked_installs:  # the archive's own stanza, now installed
            record = str(cache[name].candidate.record)
            out.append(re.sub(r"^Package: .*$", f"Package: {name}\nStatus: install ok installed",
                              record, count=1, flags=re.M))
        path.write_text("".join(s.strip() + "\n\n" for s in out))
        progress(100, 100)


# dpkg's states for a package it stopped part way through, which --configure -a finishes.
_UNFINISHED = re.compile(r"^(Status: .* )(?:unpacked|half-configured|triggers-awaited|triggers-pending)$",
                         re.M)


def _stanzas(path: Path) -> list[str]:
    return [s for s in path.read_text().split("\n\n") if s.strip()]


def _field(stanza: str, key: str) -> str:
    return next((line.split(": ", 1)[1] for line in stanza.splitlines()
                 if line.startswith(key + ": ")), "")
