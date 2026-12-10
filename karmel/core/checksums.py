"""Verify an APT package's installed files against dpkg's recorded checksums.

Reads `<root>/var/lib/dpkg/info/<package>.md5sums` (what dpkg recorded when it
unpacked the deb) and compares each file's current content. Configuration files
are skipped: users are meant to edit them. Files this user cannot read are
reported as unreadable, never as failures.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
from collections.abc import Callable, Iterable
from pathlib import Path

from karmel.core.model import ChecksumCheck, InstalledItem, Source


def _info_file(root: Path, name: str, suffix: str) -> Path | None:
    info = root / "var/lib/dpkg/info"
    # Multi-Arch: same packages keep their files as "name:arch.suffix".
    for candidate in (info / f"{name}.{suffix}", *sorted(info.glob(f"{name}:*.{suffix}"))):
        if candidate.is_file():
            return candidate
    return None


def _md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)  # md5 is what dpkg recorded
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def verify_package(root: Path, name: str) -> ChecksumCheck:
    sums = _info_file(root, name, "md5sums")
    if sums is None:
        return ChecksumCheck()
    conffiles_list = _info_file(root, name, "conffiles")
    conffiles = set(conffiles_list.read_text(errors="replace").split("\n")) if conffiles_list else set()
    checked, failed, unreadable = 0, [], []
    for line in sums.read_text(errors="replace").splitlines():
        expected, _, relative = line.partition("  ")
        path = "/" + relative
        if not relative or path in conffiles:
            continue
        try:
            actual = _md5(root / relative)
        except PermissionError:
            unreadable.append(path)
        except OSError:
            continue  # ponytail: a missing file is not a checksum failure (path-exclude, diversions)
        else:
            checked += 1
            if actual != expected:
                failed.append(path)
    return ChecksumCheck(True, checked, tuple(failed), tuple(unreadable))


# -- cache: a package version's files are checked once -----------------------

def default_cache_path() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "karmel" / "checksums.json"


class ChecksumCache:
    """Results per package name and version; a new version is checked again.

    ponytail: files changed without a version change are not noticed until the
    package updates; clear the cache file (or key by dpkg's .list mtime) if
    that ever matters.
    """

    def __init__(self, path: Path | None = None):
        self._path = path
        self._entries: dict[str, dict] = {}
        if path is not None:
            try:
                self._entries = json.loads(path.read_text())
            except (OSError, ValueError):
                self._entries = {}

    def lookup(self, name: str, version: str) -> ChecksumCheck | None:
        entry = self._entries.get(name)
        try:
            if entry and entry["version"] == version:
                return ChecksumCheck(True, entry["checked"], tuple(entry["failed"]),
                                     tuple(entry["unreadable"]))
        except (KeyError, TypeError):
            pass
        return None

    def store(self, name: str, version: str, check: ChecksumCheck) -> None:
        self._entries[name] = {"version": version, "checked": check.checked,
                               "failed": list(check.failed), "unreadable": list(check.unreadable)}

    def keep_only(self, names: Iterable[str]) -> None:
        keep = set(names)
        self._entries = {n: e for n, e in self._entries.items() if n in keep}

    def save(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._entries))
        except OSError:
            pass  # a cache we cannot write only costs a re-check next time


def verify_items(
    root: Path,
    items: Iterable[InstalledItem],
    cache: ChecksumCache,
    on_checked: Callable[[InstalledItem, ChecksumCheck], None],
    cancelled: Callable[[], bool] = lambda: False,
) -> None:
    """Check every APT item not already cached for its version; report each result."""
    apt_items = [i for i in items if i.source is Source.APT]
    try:
        for item in apt_items:
            if cancelled():
                return
            check = cache.lookup(item.name, item.version)
            if check is None:
                check = verify_package(root, item.name)
                cache.store(item.name, item.version, check)
            on_checked(item, check)
        cache.keep_only(i.name for i in apt_items)
    finally:
        cache.save()


# -- low I/O priority: hashing every installed file must not slow the desktop --

_IOPRIO_WHO_PROCESS = 1  # with who=0: the calling thread
_IOPRIO_CLASS_SHIFT = 13
_IOPRIO_CLASS_IDLE = 3
# (ioprio_set, ioprio_get) syscall numbers; x86-64 differs from the generic table.
_SYSCALLS = {"x86_64": (251, 252), "aarch64": (30, 31), "riscv64": (30, 31)}


def _syscall(index: int, *args: int) -> int:
    numbers = _SYSCALLS.get(platform.machine())
    if numbers is None:
        return -1
    return ctypes.CDLL(None, use_errno=True).syscall(numbers[index], *args)


def lower_io_priority() -> bool:
    """Put the calling thread in the idle I/O class; False if the kernel refuses."""
    return _syscall(0, _IOPRIO_WHO_PROCESS, 0, _IOPRIO_CLASS_IDLE << _IOPRIO_CLASS_SHIFT) == 0


def io_priority_class() -> int:
    """The calling thread's I/O class (0 none, 1 realtime, 2 best-effort, 3 idle); -1 unknown."""
    value = _syscall(1, _IOPRIO_WHO_PROCESS, 0)
    return value >> _IOPRIO_CLASS_SHIFT if value >= 0 else -1
