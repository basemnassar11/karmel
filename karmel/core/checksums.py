"""Judge an APT package's installed files against dpkg's recorded checksums (pure).

The backend (karmel.backends.checksums) reads what dpkg recorded and hashes the files; this holds
the comparison. Configuration files are skipped: users are meant to edit them. Files this user
cannot read are reported as unreadable, never as failures.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable

from karmel.core.model import ChecksumCheck


def judge(recorded: Iterable[tuple[str, str]], conffiles: Collection[str],
          digest_of: Callable[[str], str]) -> ChecksumCheck:
    """`recorded`: (expected md5, path relative to the root) as dpkg wrote them; `digest_of(relative)`
    gives the file's md5 now, or raises PermissionError (unreadable) or another OSError (missing)."""
    checked, failed, unreadable = 0, [], []
    for expected, relative in recorded:
        path = "/" + relative
        if not relative or path in conffiles:
            continue
        try:
            actual = digest_of(relative)
        except PermissionError:
            unreadable.append(path)
        except OSError:
            continue  # ponytail: a missing file is not a checksum failure (path-exclude, diversions)
        else:
            checked += 1
            if actual != expected:
                failed.append(path)
    return ChecksumCheck(True, checked, tuple(failed), tuple(unreadable))
