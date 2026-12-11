"""Is the package system in a state where changes can safely start? Read-only.

Used by the helper before it changes anything and again after a failure, and later by
Repair, so a broken or interrupted state is described the same way everywhere.
"""

from __future__ import annotations

from pathlib import Path

import apt
import apt_pkg

# dpkg's third Status word for a package at rest.
_AT_REST = {"installed", "config-files", "not-installed"}


def interrupted_packages(root: str | Path) -> list[str]:
    """Packages dpkg stopped part way through (half-configured, unpacked, ...)."""
    status = Path(root) / "var/lib/dpkg/status"
    with status.open() as f:
        stanzas = [(s["Package"], s.get("Status", "").split()) for s in apt_pkg.TagFile(f)]
    return sorted(name for name, words in stanzas if words and words[-1] not in _AT_REST)


def broken_packages(root: str | Path) -> list[str]:
    """Installed packages whose dependencies are not met."""
    rootdir = None if str(root) == "/" else str(root)
    cache = apt.Cache(rootdir=rootdir, memonly=True)
    return sorted(p.name for p in cache if p.is_now_broken)


def describe_problem(root: str | Path) -> str:
    """Plain words for what is wrong with the package system, or "" when nothing is."""
    parts = []
    if names := interrupted_packages(root):
        parts.append(f"A package change was interrupted part way through: {', '.join(names)}.")
    if names := broken_packages(root):
        parts.append(f"Some installed packages are missing what they need: {', '.join(names)}.")
    return " ".join([*parts, "Run Repair to fix this."]) if parts else ""
