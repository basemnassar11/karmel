"""What a Reinstall does to the APT system: download, install exactly the previewed set, mark.

Kept apart from apt_system.py (which holds Removal and Repair) and written as functions over
the same two systems: AptSystem (python-apt commit, `apt-mark`) as root, FixtureSystem for
tests, which makes the same change to a fixture root's dpkg status instead.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

import apt
import apt_pkg
from apt.progress.base import AcquireProgress

from karmel.backends.apt import AptBackend
from karmel.backends.apt_repair import open_cache
from karmel.helper.apt_system import APT_MARK, FixtureSystem, LockBusy, NotStarted, _Progress, _stanzas, is_lock_error


class Cancelled(Exception):
    """The download was stopped at the user's request; nothing was installed."""


class _Download(AcquireProgress):
    """Reports download progress as JSON-line events and stops when asked (its own class, so
    python-apt's text progress never writes to the helper's stdout)."""

    def __init__(self, progress: Callable[[int, int], None], cancelled: Callable[[], bool]):
        super().__init__()
        self._progress, self._cancelled = progress, cancelled

    def pulse(self, owner) -> bool:
        super().pulse(owner)
        self._progress(int(self.current_bytes), int(self.total_bytes))
        return not self._cancelled()


def _marked(system, name: str, expected: set[str]):
    """A fresh cache with name marked for install, as the user's own request. NotStarted if apt
    would now install anything other than `expected` (the Preview)."""
    cache = open_cache(system.root)
    try:
        installs, others = AptBackend.install_set(cache, name)
    except SystemError as error:  # apt_pkg.Error: the resolver cannot satisfy it any more
        raise NotStarted(f"It cannot be installed now: {error}") from None
    if {name, *installs, *others} != expected:
        raise NotStarted("What would be installed changed while starting.")
    return cache


def download(system, name: str, expected: set[str], progress: Callable[[int, int], None],
             cancelled: Callable[[], bool]) -> None:
    """Fetch the packages for the install; nothing on the system changes. Raises Cancelled,
    LockBusy, NotStarted, or whatever the download failed with."""
    if isinstance(system, FixtureSystem):
        if system._behaviour == "download-fails":
            raise RuntimeError("Failed to fetch the package: 404 Not Found")
        _marked(system, name, expected)
        return
    cache = _marked(system, name, expected)
    try:
        cache.fetch_archives(_Download(progress, cancelled))
    except apt.cache.FetchCancelledException:
        raise Cancelled from None
    except (apt_pkg.Error, apt.cache.LockFailedException) as error:
        if is_lock_error(error):
            raise LockBusy(str(error)) from None
        raise


def install(system, name: str, expected: set[str], progress: Callable[[int, int], None]) -> None:
    """Install exactly `expected`: the item (marked as the user's own request) and what it needs."""
    cache = _marked(system, name, expected)
    if isinstance(system, FixtureSystem):
        _fixture_install(system, cache, expected, progress)
        return
    try:
        cache.commit(fetch_progress=_Download(progress, lambda: False), install_progress=_Progress(progress))
    except (apt_pkg.Error, apt.cache.LockFailedException) as error:
        if is_lock_error(error):
            raise LockBusy(str(error)) from None
        raise


def mark(system, name: str, dependencies: list[str]) -> None:
    """The item is Explicitly Installed and what came with it is installed automatically."""
    system.mark_manual([name])
    if dependencies:
        _mark_auto(system, dependencies)


def _mark_auto(system, names: list[str]) -> None:
    if not isinstance(system, FixtureSystem):
        # names come from apt's own resolver; an argument list and "--" keep them arguments
        subprocess.run([APT_MARK, "auto", "--", *names], check=True, capture_output=True,
                       timeout=120, stdin=subprocess.DEVNULL)
        return
    path = system.root / "var/lib/apt/extended_states"
    have = path.read_text() if path.exists() else ""
    path.write_text(have + "".join(
        f"Package: {n}\nArchitecture: amd64\nAuto-Installed: 1\n\n" for n in names if f"Package: {n}\n" not in have))


def _field_of(stanza: str) -> str:
    return next((line.split(": ", 1)[1] for line in stanza.splitlines() if line.startswith("Package: ")), "")


def _fixture_install(system: FixtureSystem, cache, expected: set[str], progress) -> None:
    """The fixture's install: dpkg's status gains each package's stanza, as installed."""
    if system._behaviour == "does-nothing":
        return
    path = system.root / "var/lib/dpkg/status"
    kept = [s for s in _stanzas(path) if _field_of(s) not in expected]  # a package left in the rc state
    new = []
    for name in sorted(expected):
        record = str(cache[name].candidate.record)
        new.append(record.replace(f"Package: {name}", f"Package: {name}\nStatus: install ok installed", 1))
    path.write_text("".join(s.strip() + "\n\n" for s in [*kept, *new]))
    progress(100, 100)
