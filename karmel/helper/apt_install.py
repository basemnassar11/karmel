"""What a Reinstall does to the APT system: download, install exactly the previewed set, mark.

The packages are marked here, as the user's own request, and checked against the Preview; the
system (apt_system.AptSystem as root, FixtureSystem for tests) does the fetching, installing and
marking.
"""

from __future__ import annotations

from collections.abc import Callable

import apt_pkg

from karmel.backends.apt import AptBackend
from karmel.backends.apt_repair import open_cache
from karmel.helper.apt_system import Cancelled, NotStarted  # noqa: F401  (Cancelled is part of this module's interface)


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
    system.fetch(_marked(system, name, expected), progress, cancelled)


def install(system, name: str, expected: set[str], progress: Callable[[int, int], None]) -> None:
    """Install exactly `expected`: the item (marked as the user's own request) and what it needs."""
    system.commit_install(_marked(system, name, expected), expected, progress)


def mark(system, name: str, dependencies: list[str]) -> None:
    """The item is Explicitly Installed and what came with it is installed automatically."""
    system.mark_manual([name])
    if dependencies:
        system.mark_auto(dependencies)
