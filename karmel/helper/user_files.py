"""Which files in a user's home the helper may move to the Trash, and the move itself.

Two layers, because the helper must not read a user's home as root:
- check_leftover_path is pure string work and runs in the root helper at plan time: the path
  must be exactly one of the Leftover User Data folders the Preview offered for the item.
- check_on_disk and trash_paths run in the child that has dropped to the user: regular files
  and directories only, with no symlink anywhere on the way down from the home folder.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from pathlib import Path

from karmel.backends.userdata import DATA_ROOTS


class UnsafePath(Exception):
    """The path is not one the helper may touch; the message says why in plain words."""


def check_leftover_path(text: str, home: Path, names: Iterable[str]) -> Path:
    """`text` must be exactly <home>/<data root>/<name> for one of the item's names.
    Nothing is read from disk; spelling variants (`..`, a trailing slash) never match."""
    for name in names:
        for root in DATA_ROOTS:
            if text == f"{home}/{root}/{name}":
                return home / root / name
    raise UnsafePath(f"{text!r} is not Leftover User Data that was offered for this item.")


def check_on_disk(path: Path, home: Path, allow_link: bool = False) -> None:
    """A regular file or a directory below home, and no symlink at or above it (below home).
    With `allow_link`, the path itself may be a link (it is the link that moves, never its target)."""
    try:
        relative = path.relative_to(home)
    except ValueError:
        raise UnsafePath(f"{path} is not inside your home folder.") from None
    if not relative.parts or ".." in relative.parts:
        raise UnsafePath(f"{path} is not a file or folder inside your home folder.")
    current = home
    for part in relative.parts:
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            raise UnsafePath(f"{path} does not exist.") from None
        if stat.S_ISLNK(mode) and not (allow_link and current == path):
            raise UnsafePath(f"{current} is a link, so {path} could lead outside your home folder.")
    if allow_link and stat.S_ISLNK(mode):
        return
    if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
        raise UnsafePath(f"{path} is not a regular file or a folder.")


def trash_paths(paths: Iterable[Path], home: Path, allow_link: bool = False) -> dict[str, str]:
    """Move each path to the Trash of the user this process is. Returns path -> "" when it
    moved, or the reason it did not. One failure never stops the others. Never deletes."""
    from gi.repository import Gio, GLib  # after the fork: GLib state is then the child's own

    outcomes: dict[str, str] = {}
    for path in paths:
        try:
            check_on_disk(path, home, allow_link)
            Gio.File.new_for_path(str(path)).trash(None)
            outcomes[str(path)] = ""
        except UnsafePath as error:
            outcomes[str(path)] = str(error)
        except GLib.Error as error:
            outcomes[str(path)] = f"It could not be moved to the Trash: {error.message}"
    return outcomes
