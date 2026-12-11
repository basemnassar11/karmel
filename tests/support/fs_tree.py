"""Build a fixture filesystem tree: a fake machine's home folder, /opt and /usr/local.

Used by the AppImage and Manual Install tests, which read real files in a temp dir.
"""

from __future__ import annotations

import os
from pathlib import Path

# ELF header, 8 more header bytes, then the AppImage marker "AI" plus type 2.
APPIMAGE_MAGIC = b"\x7fELF" + b"\x02\x01\x01\x00" + b"AI\x02" + b"\x00" * 16


class FsTree:
    """A temp dir standing in for / ; home is <root>/home/user."""

    def __init__(self, root: Path):
        self.root = root
        self.home = root / "home" / "user"
        self.home.mkdir(parents=True)

    def file(self, path: str | Path, data: bytes = b"x", mode: int = 0o644) -> Path:
        """Create a file; a path starting with ~/ is under home, else under the fake root."""
        p = self._resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        os.chmod(p, mode)
        return p

    def appimage(self, path: str | Path, mode: int = 0o755) -> Path:
        return self.file(path, APPIMAGE_MAGIC + b"payload", mode)

    def directory(self, path: str | Path, mode: int = 0o755) -> Path:
        p = self._resolve(path)
        p.mkdir(parents=True, exist_ok=True)
        os.chmod(p, mode)
        return p

    def launcher(self, path: str | Path, exec_: str = "/bin/true", extra: str = "") -> Path:
        text = f"[Desktop Entry]\nType=Application\nName=Fixture\nExec={exec_}\n{extra}"
        return self.file(path, text.encode())

    def symlink(self, path: str | Path, target: str) -> Path:
        """Create a symlink; the target is stored as given (absolute means inside the fake root)."""
        p = self._resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.symlink_to(target)
        return p

    def dpkg_owns(self, *paths: str) -> None:
        """Record paths as owned by a package, in dpkg's info/*.list format."""
        info = self.root / "var/lib/dpkg/info"
        info.mkdir(parents=True, exist_ok=True)
        n = len(list(info.glob("*.list")))
        (info / f"pkg{n}.list").write_text("".join(f"{p}\n" for p in paths))

    def _resolve(self, path: str | Path) -> Path:
        s = str(path)
        if s.startswith("~/"):
            return self.home / s[2:]
        return self.root / s.lstrip("/")
