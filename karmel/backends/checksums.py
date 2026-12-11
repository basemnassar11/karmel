"""Reading dpkg's checksums and the installed files for the Checksum check (the I/O the core does not do).

Reads `<root>/var/lib/dpkg/info/<package>.md5sums` (what dpkg recorded when it unpacked the deb),
hashes each file and hands both to `core.checksums.judge`. The results are cached per package in a file,
keyed by name, version and each file's mtime and size, so a file changed after the check is checked again.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
from collections.abc import Callable, Iterable
from pathlib import Path

from karmel.core.checksums import judge
from karmel.core.model import ChecksumCheck, InstalledItem, Source


def _info_file(root: Path, name: str, suffix: str) -> Path | None:
    info = root / "var/lib/dpkg/info"
    # Multi-Arch: same packages keep their files as "name:arch.suffix".
    for candidate in (info / f"{name}.{suffix}", *sorted(info.glob(f"{name}:*.{suffix}"))):
        if candidate.is_file():
            return candidate
    return None


def hash_file(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)  # md5 is what dpkg recorded
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _recorded(root: Path, name: str) -> tuple[list[tuple[str, str]], set[str]] | None:
    """dpkg's (md5, relative path) lines for the package and its conffiles; None when it recorded none."""
    sums = _info_file(root, name, "md5sums")
    if sums is None:
        return None
    conffiles_list = _info_file(root, name, "conffiles")
    conffiles = set(conffiles_list.read_text(errors="replace").split("\n")) if conffiles_list else set()
    lines = [tuple(line.partition("  ")[::2]) for line in sums.read_text(errors="replace").splitlines()]
    return lines, conffiles


def verify_package(root: Path, name: str) -> ChecksumCheck:
    found = _recorded(root, name)
    if found is None:
        return ChecksumCheck()
    lines, conffiles = found
    return judge(lines, conffiles, lambda relative: hash_file(root / relative))


def file_signature(root: Path, name: str) -> dict[str, list[int]]:
    """Each recorded file's [mtime_ns, size] now: what tells the cache a file changed since its check."""
    found = _recorded(root, name)
    signature: dict[str, list[int]] = {}
    for _expected, relative in (found[0] if found else ()):
        try:
            stat = os.stat(root / relative)
        except OSError:
            continue
        signature["/" + relative] = [stat.st_mtime_ns, stat.st_size]
    return signature


# -- cache: a package version's files are checked once -----------------------

def default_cache_path() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "karmel" / "checksums.json"


class ChecksumCache:
    """Results per package name and version; a new version, or any recorded file whose mtime or size
    changed since the check, is checked again."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._entries: dict[str, dict] = {}
        if path is not None:
            try:
                self._entries = json.loads(path.read_text())
            except (OSError, ValueError):
                self._entries = {}

    def lookup(self, name: str, version: str, signature: dict[str, list[int]]) -> ChecksumCheck | None:
        entry = self._entries.get(name)
        try:
            if entry and entry["version"] == version and entry["signature"] == signature:
                return ChecksumCheck(True, entry["checked"], tuple(entry["failed"]),
                                     tuple(entry["unreadable"]))
        except (KeyError, TypeError):
            pass
        return None

    def store(self, name: str, version: str, signature: dict[str, list[int]], check: ChecksumCheck) -> None:
        self._entries[name] = {"version": version, "signature": signature, "checked": check.checked,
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
    """Check every APT item not already cached for its version and files; report each result."""
    apt_items = [i for i in items if i.source is Source.APT]
    try:
        for item in apt_items:
            if cancelled():
                return
            signature = file_signature(root, item.name)  # before hashing: a change meanwhile shows next time
            check = cache.lookup(item.name, item.version, signature)
            if check is None:
                check = verify_package(root, item.name)
                cache.store(item.name, item.version, signature, check)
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
