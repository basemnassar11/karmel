"""Find the privileged parts an item ships: setuid programs, root services, autostart entries.

Facts only; the trust rules decide what they mean. `root` is "/" on a real machine and a
fixture tree in tests, and every path reported is as the machine sees it (without root).
"""

from __future__ import annotations

import os
import re
import shlex
import stat
from collections.abc import Iterable
from pathlib import Path

from karmel.backends.desktop_entry import exec_program, read_entry
from karmel.core.model import ShippedPrivileges

_SYSTEM_UNIT = re.compile(r"^/(?:usr/)?lib/systemd/system/[^/]+\.service$"
                          r"|^/etc/systemd/system/[^/]+\.service$"
                          r"|^/usr/local/lib/systemd/system/[^/]+\.service$")
_AUTOSTART = re.compile(r"^/etc/xdg/autostart/[^/]+\.desktop$")
# Where an administrator or an unpackaged install puts system units, and the login-time folders.
_UNIT_DIRS = ("etc/systemd/system", "usr/local/lib/systemd/system")
_AUTOSTART_DIRS = ("etc/xdg/autostart",)


def shipped_by_package(root: Path, files: Iterable[str]) -> ShippedPrivileges:
    """What the files a package owns (dpkg's .list) include."""
    setuid, services, autostart = [], [], []
    for logical in files:
        path = root / logical.lstrip("/")
        try:
            mode = path.lstat().st_mode
        except OSError:
            continue
        if not stat.S_ISREG(mode):
            continue
        if mode & (stat.S_ISUID | stat.S_ISGID):
            setuid.append(logical)
        if _SYSTEM_UNIT.match(logical):
            unit = _unit(path)
            if unit and unit[0]:
                services.append(logical)
        elif _AUTOSTART.match(logical) and _shows_at_login(read_entry(path)):
            autostart.append(logical)
    return ShippedPrivileges(tuple(setuid), tuple(services), tuple(autostart))


def shipped_inside(root: Path, path: Path) -> tuple[str, ...]:
    """Setuid and setgid regular files in a file or directory tree (symlinks not followed)."""
    found = []
    for dirpath, _dirs, names in os.walk(path):
        for name in names:
            if _is_setuid(Path(dirpath, name)):
                found.append(_logical(root, Path(dirpath, name)))
    if path.is_file() and not path.is_symlink() and _is_setuid(path):
        found.append(_logical(root, path))
    return tuple(sorted(found))


def started_by(root: Path, home: Path, program: str) -> ShippedPrivileges:
    """Root services and autostart entries that start `program` or something inside it.

    This is how a Manual Install or AppImage "ships" them: no package lists them, so
    we look for the unit or entry that points into the install.
    """
    services, autostart = [], []
    for d in _UNIT_DIRS:
        for unit in _files(root / d, ".service"):
            parsed = _unit(unit)
            if parsed and parsed[0] and any(_inside(e, program) for e in parsed[1]):
                services.append(_logical(root, unit))
    folders = [root / d for d in _AUTOSTART_DIRS] + [home / ".config/autostart"]
    for d in folders:
        for desktop in _files(d, ".desktop"):
            entry = read_entry(desktop)
            if _shows_at_login(entry) and _inside(exec_program(entry), program):
                autostart.append(_logical(root, desktop))
    return ShippedPrivileges((), tuple(services), tuple(autostart))


def combine(*parts: ShippedPrivileges) -> ShippedPrivileges:
    return ShippedPrivileges(
        tuple(sorted({f for p in parts for f in p.setuid_files})),
        tuple(sorted({f for p in parts for f in p.root_services})),
        tuple(sorted({f for p in parts for f in p.autostart_entries})),
    )


def _is_setuid(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and bool(mode & (stat.S_ISUID | stat.S_ISGID))


def _logical(root: Path, path: Path) -> str:
    try:
        return "/" + str(path.relative_to(root))
    except ValueError:  # e.g. a home folder outside the fixture root
        return str(path)


def _files(folder: Path, suffix: str) -> list[Path]:
    try:
        with os.scandir(folder) as it:
            return sorted(Path(e.path) for e in it
                          if e.name.endswith(suffix) and e.is_file(follow_symlinks=False))
    except OSError:
        return []


def _shows_at_login(entry: dict[str, str] | None) -> bool:
    return entry is not None and entry.get("Hidden", "").lower() != "true"


def _inside(program: str | None, folder_or_file: str) -> bool:
    return bool(program) and (
        program == folder_or_file or program.startswith(folder_or_file.rstrip("/") + "/"))


def _unit(path: Path) -> tuple[bool, list[str]] | None:
    """(runs as root, programs its ExecStart lines start) for a unit file, or None if unreadable.

    ponytail: only [Service] User= and DynamicUser= are read; drop-ins and
    systemd's own defaults for the unit are not.
    """
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    settings: dict[str, str] = {}
    programs: list[str] = []
    in_service = False
    for line in (l.strip() for l in lines):
        if line.startswith("["):
            in_service = line == "[Service]"
        elif in_service and "=" in line and not line.startswith(("#", ";")):
            key, _, value = line.partition("=")
            settings[key.strip()] = value.strip()
            if key.strip() == "ExecStart":
                programs.append(_exec_program(value))
    user = settings.get("User", "root")
    return user in ("root", "0") and settings.get("DynamicUser", "").lower() not in (
        "yes", "true", "1", "on"), [p for p in programs if p]


def _exec_program(value: str) -> str:
    """The program of an ExecStart line, without systemd's leading -, @, +, !, : prefixes."""
    try:
        words = shlex.split(value.lstrip("-@+!: "))
    except ValueError:
        return ""
    return words[0] if words else ""
