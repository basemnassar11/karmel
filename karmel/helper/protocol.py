"""The wire format between the window and the helper: the plan in, JSON lines out.

Pure data, no I/O and no python-apt, so the window imports it too. The helper
trusts nothing here until parse_plan has accepted it: stdin is attacker-controlled
(any local user can run pkexec with any bytes), and this is the first gate.
"""

from __future__ import annotations

import enum
import json
import posixpath
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

from karmel.core.fingerprint import fingerprint
from karmel.core.model import CleanupKind, Preview, RemovalMode, Source
from karmel.core.repair import RepairPreview

# One polkit action per Operation kind; the plan must name the one polkit authorised.
ACTIONS = ("remove", "cleanup", "reinstall", "repair")
IMPLEMENTED = ("remove", "repair")
PLAN_VERSION = 1
MAX_PLAN_BYTES = 128 * 1024
MAX_KEPT = 500
MAX_USER_DATA = 50  # ticked Leftover User Data folders in one plan
MAX_CLEANUP_FILES = 100  # launchers, autostart entries and icons in one plan
# The plan's "source" for each Source the helper removes. An AppImage or Manual Install plan
# names its item by absolute path (items[0]) instead of a package name.
PLAN_SOURCES = {Source.APT: "apt", Source.APPIMAGE: "appimage", Source.MANUAL: "manual"}
FILE_SOURCES = ("appimage", "manual")


class Exit(enum.IntEnum):
    """The helper's exit codes. Never 126 or 127: pkexec uses those for "dismissed" and
    "not authorized", and a helper that exited with them would be indistinguishable."""

    OK = 0
    FAILED = 1  # started, did not work; the result line says what state it left
    REFUSED = 2  # bad input or not allowed; nothing was changed
    NOTHING_CHANGED = 3  # the system changed since the Preview, or the user cancelled
    LOCK_BUSY = 4  # another program holds the package lock; nothing was changed
    INTERRUPTED = 5  # stopped part way; the result line says what state it left


# Debian package names (policy 5.6.1): lower-case letters, digits and + - . only, at
# least two characters, starting alphanumeric; an optional :architecture. No shell
# metacharacter, space, slash or leading dash can pass, whatever uses the name later.
NAME_RE = re.compile(r"[a-z0-9][a-z0-9+.\-]{1,127}(:[a-z0-9\-]{1,32})?")
FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")
_KEYS = {"version", "action", "source", "mode", "items", "mark_explicit", "fingerprint"}
_OPTIONAL_KEYS = {"user_data", "cleanup_files"}  # absent means none
_MODES = {m.name.lower(): m for m in RemovalMode}


class PlanRejected(Exception):
    """The plan is not acceptable; the message is plain language for the user."""


@dataclass(frozen=True)
class Plan:
    action: str
    source: str
    mode: RemovalMode
    items: tuple[str, ...]
    mark_explicit: tuple[str, ...]
    fingerprint: str
    user_data: tuple[str, ...] = ()  # ticked Leftover User Data folders, moved to the Trash
    cleanup_files: tuple[str, ...] = ()  # AppImage/Manual Install: ticked launchers, autostart entries, icons

    def to_dict(self) -> dict:
        extra = {"user_data": list(self.user_data)} if self.user_data else {}
        if self.cleanup_files:
            extra["cleanup_files"] = list(self.cleanup_files)
        return {
            "version": PLAN_VERSION, "action": self.action, "source": self.source,
            "mode": self.mode.name.lower(), "items": list(self.items),
            "mark_explicit": list(self.mark_explicit), "fingerprint": self.fingerprint, **extra,
        }

    def to_line(self) -> bytes:
        return json.dumps(self.to_dict()).encode() + b"\n"


def plan_from_preview(preview: Preview, user_data: Iterable[Path] = (),
                      ticked_steps: Collection[CleanupKind] | None = None) -> Plan:
    """The plan for a confirmed Preview: the item, the unticked dependencies, the fingerprint,
    and the Leftover User Data the user left ticked (none by default: never silent).
    An AppImage or Manual Install is named by its path; its launcher, autostart entries and
    icons go along only when the "Launchers and icons" step is ticked (None: every step is)."""
    source = PLAN_SOURCES.get(preview.item.source)
    if source is None:
        raise ValueError("only APT, AppImage and Manual Install Removals reach the helper in this version")
    files = {}
    if source != "apt":
        launchers = ticked_steps is None or CleanupKind.LAUNCHERS_AND_ICONS in ticked_steps
        files = {"items": (str(preview.files[0].path),),
                 "cleanup_files": tuple(str(f.path) for f in preview.cleanup_files) if launchers else ()}
    return Plan(**{
        "action": "remove", "source": source, "mode": preview.mode, "items": (preview.item.name,),
        "mark_explicit": preview.mark_explicit,
        "fingerprint": fingerprint(preview.item, preview.mode, preview),
        "user_data": tuple(str(p) for p in user_data), **files,
    })


def plan_from_repair(preview: RepairPreview) -> Plan:
    """The plan for a confirmed Repair: no items (it repairs the whole package system), only the fingerprint."""
    return Plan("repair", "apt", RemovalMode.REMOVE, (), (), preview.fingerprint)


def parse_plan(raw: bytes, argv_action: str) -> Plan:
    """Validate one line of stdin. Raise PlanRejected for anything not exactly a plan."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # includes UnicodeDecodeError
        raise PlanRejected("The plan is not valid JSON.") from None
    if not isinstance(data, dict) or not _KEYS <= set(data) <= _KEYS | _OPTIONAL_KEYS:
        raise PlanRejected("The plan does not have exactly the expected fields.")
    if type(data["version"]) is not int or data["version"] != PLAN_VERSION:
        raise PlanRejected("The plan is for a different version of Karmel.")
    action = data["action"]
    if action != argv_action:
        raise PlanRejected("The plan does not match the action that was approved.")
    if action not in IMPLEMENTED:
        raise PlanRejected(f"The action {action!r} is not available in this version.")
    if data["source"] not in ("apt", *FILE_SOURCES):
        raise PlanRejected("Only APT packages, AppImages and Manual Installs can be removed in this version.")
    mode = _MODES.get(data["mode"]) if isinstance(data["mode"], str) else None
    if mode is None:
        raise PlanRejected("The removal mode is not one of the known modes.")
    if action == "repair":
        if data["mode"] != "remove" or data["items"] != [] or data["mark_explicit"] != [] or {"user_data", "cleanup_files"} & set(data):
            raise PlanRejected("A repair names no items.")
        return Plan(action, "apt", mode, (), (), _fingerprint(data))
    if data["source"] in FILE_SOURCES:
        return _file_plan(data, action, mode)
    if "cleanup_files" in data:
        raise PlanRejected("Only an AppImage or Manual Install plan names launcher files.")
    items = _names(data["items"], "items")
    if len(items) != 1:
        raise PlanRejected("A removal names exactly one item.")
    kept = _names(data["mark_explicit"], "mark_explicit", limit=MAX_KEPT)
    if items[0] in kept:
        raise PlanRejected("The item being removed cannot also be kept.")
    return Plan(action, "apt", mode, items, kept, _fingerprint(data), _user_data(data.get("user_data", [])))


def _file_plan(data: dict, action: str, mode: RemovalMode) -> Plan:
    """Shape only: the helper checks where each path is, and that it is this item's."""
    items = _paths(data["items"], "items", limit=1)
    if len(items) != 1 or data["mark_explicit"] != []:
        raise PlanRejected("A removal names exactly one item.")
    return Plan(action, data["source"], mode, items, (), _fingerprint(data),
                _user_data(data.get("user_data", [])),
                _paths(data.get("cleanup_files", []), "cleanup_files", MAX_CLEANUP_FILES))


def _paths(value, field: str, limit: int) -> tuple[str, ...]:
    """Absolute, already tidy paths (no "..", "//", "." or trailing slash), so no spelling variant gets through."""
    if not isinstance(value, list) or len(value) > limit:
        raise PlanRejected(f"The plan's {field} must be a short list of paths.")
    for path in value:
        if (not isinstance(path, str) or not path.startswith("/") or "\0" in path or len(path) > 4096
                or posixpath.normpath(path) != path):
            raise PlanRejected(f"The plan's {field} contains something that is not a plain absolute path.")
    if len(set(value)) != len(value):
        raise PlanRejected(f"The plan's {field} repeats a path.")
    return tuple(value)


def _fingerprint(data: dict) -> str:
    digest = data["fingerprint"]
    if not isinstance(digest, str) or not FINGERPRINT_RE.fullmatch(digest):
        raise PlanRejected("The plan's fingerprint is malformed.")
    return digest


def _user_data(value) -> tuple[str, ...]:
    """Only the shape here; the helper checks each path against the item's own folders."""
    if not isinstance(value, list) or len(value) > MAX_USER_DATA:
        raise PlanRejected("The plan's user_data must be a short list of folders.")
    for path in value:
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path or len(path) > 4096:
            raise PlanRejected("The plan's user_data contains something that is not an absolute path.")
    if len(set(value)) != len(value):
        raise PlanRejected("The plan's user_data repeats a folder.")
    return tuple(value)


def _names(value, field: str, limit: int = 1) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > limit:
        raise PlanRejected(f"The plan's {field} must be a short list of package names.")
    for name in value:
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise PlanRejected(f"The plan's {field} contains something that is not a package name.")
    if len(set(value)) != len(value):
        raise PlanRejected(f"The plan's {field} repeats a package name.")
    return tuple(value)


def encode_event(event: str, **fields) -> bytes:
    return json.dumps({"event": event, **fields}).encode() + b"\n"
