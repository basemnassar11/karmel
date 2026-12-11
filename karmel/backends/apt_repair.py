"""What apt's fix-broken would do, read through python-apt in memory. Changes nothing."""

from __future__ import annotations

from pathlib import Path

import apt
import apt_pkg

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import broken_packages, interrupted_packages
from karmel.core.repair import RepairSimulation


def open_cache(root: str | Path) -> apt.Cache:
    return apt.Cache() if str(root) == "/" else apt.Cache(rootdir=str(root), memonly=True)


def mark_fix(cache: apt.Cache) -> tuple[dict[str, str], set[str]]:
    """Let apt's resolver mark its fix for broken dependencies: ({name: version} to
    install, names to remove). Raises apt_pkg.Error when it cannot fix them."""
    cache.fix_broken()
    changes = cache.get_changes()
    return (
        {p.name: p.candidate.version for p in changes if not p.marked_delete},
        {p.name for p in changes if p.marked_delete},
    )


def simulate_repair(root: str | Path) -> RepairSimulation:
    interrupted, broken = tuple(interrupted_packages(root)), tuple(broken_packages(root))
    if not (interrupted or broken):
        return RepairSimulation()
    try:
        installs, removals = mark_fix(open_cache(root))
    except apt_pkg.Error as error:
        return RepairSimulation(interrupted, broken, unresolved=str(error))
    return RepairSimulation(
        interrupted, broken, tuple(sorted(installs.items())),
        tuple(AptBackend(root).installed_items(sorted(removals)).values()))
