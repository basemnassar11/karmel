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
from karmel.core.model import CleanupKind, LeftBehindKind, Preview, RemovalMode, Source
from karmel.core.repair import RepairPreview

# One polkit action per Operation kind; the plan must name the one polkit authorised.
ACTIONS = ("remove", "cleanup", "reinstall", "repair")
IMPLEMENTED = ("remove", "reinstall", "repair")
PLAN_VERSION = 1
MAX_PLAN_BYTES = 128 * 1024
MAX_KEPT = 500
MAX_USER_DATA = 50  # ticked Leftover User Data folders in one plan
MAX_CLEANUP_FILES = 100  # launchers, autostart entries and icons in one plan
MAX_OLD_REVISIONS = 1000
MAX_LEFT_BEHIND = 1000  # Left-behind Entries confirmed in one plan
# An AppImage or Manual Install plan names its item by absolute path (items[0]), not by name.
FILE_SOURCES = ("appimage", "manual")
# The Cleanup Steps the helper can run per Source, in the order they run (a step's wire name is its kind's).
APT_STEPS = tuple(k.name.lower() for k in (
    CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE))
SNAP_STEPS = (CleanupKind.OLD_SNAP_REVISIONS.name.lower(),)
LEFT_BEHIND_STEP = CleanupKind.LEFT_BEHIND.name.lower()  # any Source
LEFT_BEHIND_KINDS = tuple(k.name for k in LeftBehindKind)
FILE_STEPS = (CleanupKind.LAUNCHERS_AND_ICONS.name.lower(),)
FLATPAK_STEPS = (CleanupKind.UNUSED_RUNTIMES.name.lower(),)
STEPS = {source: (*steps, LEFT_BEHIND_STEP) for source, steps in {
    "apt": APT_STEPS, "snap": SNAP_STEPS, "flatpak": FLATPAK_STEPS, "appimage": FILE_STEPS, "manual": FILE_STEPS}.items()}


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
# Snap names (lower-case words joined by single hyphens) and revisions ("9313", or "x1" for a local snap).
SNAP_NAME_RE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
SNAP_REVISION_RE = re.compile(r"x?[0-9]{1,12}")
# A Flatpak ref: app/<id>/<arch>/<branch> or runtime/<name>/<arch>/<branch>; no slash, space or leading dash in a part.
REF_RE = re.compile(r"(app|runtime)/[A-Za-z0-9][A-Za-z0-9_.\-]{0,254}/[A-Za-z0-9_\-]{1,32}/[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}")
SOURCES = ("apt", "snap", "flatpak", *FILE_SOURCES)
_KEYS = {"version", "action", "source", "mode", "items", "mark_explicit", "fingerprint", "old_revisions", "steps"}
# user_data, cleanup_files and left_behind absent mean none; per_user is for Flatpak only;
# history and restore_snapshot are a Reinstall's.
_OPTIONAL_KEYS = {"user_data", "per_user", "cleanup_files", "left_behind", "history", "restore_snapshot"}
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
    steps: tuple[str, ...] = ()  # the ticked Cleanup Steps, by wire name (STEPS[source]): the one place the choice lives
    user_data: tuple[str, ...] = ()  # ticked Leftover User Data folders, moved to the Trash
    # Snap only: the (snap, revision) pairs the ticked "old versions of other snaps" step removes.
    old_revisions: tuple[tuple[str, str], ...] = ()
    per_user: bool = False  # Flatpak only: the item lives in the user installation
    history: str = ""  # Reinstall only: the id of the History record of the removal it undoes
    restore_snapshot: bool = False  # Reinstall of a snap only: also restore snapd's backup snapshot
    # AppImage and Manual Install only: the ticked launchers, autostart entries and icons.
    cleanup_files: tuple[str, ...] = ()
    # The Left-behind Entries the Preview showed, as (kind name, path, detail). The helper scans
    # again after the Removal and only acts on what is still dangling (and on new ones).
    left_behind: tuple[tuple[str, str, str], ...] = ()

    def to_dict(self) -> dict:
        extra = {"user_data": list(self.user_data)} if self.user_data else {}
        if self.action == "reinstall":
            extra |= {"history": self.history, "restore_snapshot": self.restore_snapshot}
        if self.left_behind:
            extra["left_behind"] = [list(e) for e in self.left_behind]
        if self.source == "flatpak":
            extra["per_user"] = self.per_user
        if self.cleanup_files:
            extra["cleanup_files"] = list(self.cleanup_files)
        return {
            "version": PLAN_VERSION, "action": self.action, "source": self.source,
            "mode": self.mode.name.lower(), "items": list(self.items),
            "mark_explicit": list(self.mark_explicit), "fingerprint": self.fingerprint,
            "steps": list(self.steps), "old_revisions": [list(r) for r in self.old_revisions], **extra,
        }

    def to_line(self) -> bytes:
        return json.dumps(self.to_dict()).encode() + b"\n"


@dataclass(frozen=True)
class StepResult:
    name: str  # one of APT_STEPS
    outcome: str  # "done", "failed" or "skipped"
    space_freed: int = 0  # bytes; measured, so it can be negative when other programs wrote meanwhile
    reason: str = ""  # why a step failed or was skipped
    cleaned: tuple[str, ...] = ()  # package or file names the step took

    def to_dict(self) -> dict:
        return {"name": self.name, "outcome": self.outcome, "space_freed": self.space_freed,
                "reason": self.reason, "cleaned": list(self.cleaned)}

    @staticmethod
    def from_dict(data: dict) -> StepResult | None:
        """A step from the helper's result line; None when it is not one."""
        try:
            return StepResult(
                str(data["name"]), str(data["outcome"]), int(data["space_freed"]),
                str(data.get("reason", "")), tuple(str(n) for n in data.get("cleaned", ())))
        except (KeyError, TypeError, ValueError):
            return None


def plan_from_preview(preview: Preview, user_data: Iterable[Path] = (),
                      ticked_steps: Collection[CleanupKind] | None = None) -> Plan:
    """The plan for a confirmed Preview: the item, the unticked dependencies, the fingerprint,
    the Cleanup Steps the user left ticked (the Preview's own defaults when ticked_steps is None;
    steps the helper cannot run for this Source are left out), those steps' entries (a snap's old
    revisions, an AppImage's or Manual Install's launchers and icons), and the Leftover User Data
    left ticked (none by default: never silent). An AppImage or Manual Install is named by its path."""
    source = preview.item.source
    flatpak = source is Source.FLATPAK
    if source not in (Source.APT, Source.SNAP, Source.FLATPAK, Source.APPIMAGE, Source.MANUAL):
        raise ValueError("only APT, Snap, Flatpak, AppImage and Manual Install Removals reach the helper in this version")
    if ticked_steps is None:
        ticked_steps = [s.kind for s in preview.cleanup_steps if s.ticked]
    names = {k.name.lower() for k in ticked_steps}
    old = tuple(
        (e.name, e.revision) for step in preview.cleanup_steps
        if step.kind is CleanupKind.OLD_SNAP_REVISIONS and step.ticked and step.kind in ticked_steps
        for e in step.entries)
    files = {}
    if source in (Source.APPIMAGE, Source.MANUAL):
        launchers = CleanupKind.LAUNCHERS_AND_ICONS in ticked_steps
        files = {"items": (str(preview.files[0].path),),
                 "cleanup_files": tuple(str(f.path) for f in preview.cleanup_files) if launchers else ()}
    confirmed = tuple(dict.fromkeys(  # a mime type listed in two groups is one entry to the helper
        (e.left_behind.kind.name, str(e.left_behind.path), e.left_behind.detail)
        for step in preview.cleanup_steps
        if step.kind is CleanupKind.LEFT_BEHIND and step.kind in ticked_steps
        for e in step.entries if e.left_behind))
    return Plan(**{
        "action": "remove", "source": source.name.lower(), "mode": preview.mode,
        "items": (preview.item.flatpak.ref if flatpak else preview.item.name,),
        "mark_explicit": preview.mark_explicit,
        "fingerprint": fingerprint(preview.item, preview.mode, preview), "old_revisions": old,
        "steps": tuple(n for n in STEPS[source.name.lower()] if n in names),
        "user_data": tuple(str(p) for p in user_data), "left_behind": confirmed,
        "per_user": flatpak and preview.item.flatpak.per_user, **files,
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
    source = data["source"]
    if source not in SOURCES:
        raise PlanRejected("Only APT packages, snaps, Flatpaks, AppImages and Manual Installs can be removed in this version.")
    mode = _MODES.get(data["mode"]) if isinstance(data["mode"], str) else None
    if mode is None:
        raise PlanRejected("The removal mode is not one of the known modes.")
    snap = source == "snap"
    flatpak = source == "flatpak"
    if flatpak != ("per_user" in data) or (flatpak and type(data["per_user"]) is not bool):
        raise PlanRejected("Only a Flatpak plan says, with true or false, which installation it is for.")
    if action == "repair":
        if (source != "apt" or data["mode"] != "remove" or data["items"] != [] or data["mark_explicit"] != []
                or data["old_revisions"] != [] or data["steps"] != []
                or {"user_data", "per_user", "cleanup_files", "left_behind", "history", "restore_snapshot"} & set(data)):
            raise PlanRejected("A repair names no items.")
        return Plan(action, "apt", mode, (), (), _fingerprint(data))
    if action == "reinstall":
        from karmel.helper.protocol_reinstall import parse_reinstall  # here: it uses this module's checks

        return parse_reinstall(data, source, mode, snap, flatpak)
    if "history" in data or "restore_snapshot" in data:
        raise PlanRejected("Only a reinstall names a History record.")
    if source in FILE_SOURCES:
        return _file_plan(data, action, mode)
    if "cleanup_files" in data:
        raise PlanRejected("Only an AppImage or Manual Install plan names launcher files.")
    items = _refs(data["items"]) if flatpak else _names(data["items"], "items", snap=snap)
    if len(items) != 1:
        raise PlanRejected("A removal names exactly one item.")
    kept = _names(data["mark_explicit"], "mark_explicit", limit=MAX_KEPT)
    if (snap or flatpak) and kept:
        raise PlanRejected("A snap or Flatpak removal has no packages to keep.")
    old_revisions = _old_revisions(data["old_revisions"])
    if old_revisions and not snap:
        raise PlanRejected("Only a snap removal can name old revisions.")
    if items[0] in kept:
        raise PlanRejected("The item being removed cannot also be kept.")
    steps = _steps(data["steps"], source)
    if old_revisions and "old_snap_revisions" not in steps:
        raise PlanRejected("Old revisions are named but their cleanup step is not ticked.")
    return Plan(action, source, mode, items, kept, _fingerprint(data), steps,
                _user_data(data.get("user_data", [])), old_revisions, flatpak and data["per_user"],
                left_behind=_left_behind(data.get("left_behind", []), steps))


def _file_plan(data: dict, action: str, mode: RemovalMode) -> Plan:
    """Shape only: the helper checks where each path is, and that it is this item's."""
    items = _paths(data["items"], "items", limit=1)
    if len(items) != 1 or data["mark_explicit"] != [] or data["old_revisions"] != []:
        raise PlanRejected("A removal names exactly one item.")
    steps = _steps(data["steps"], data["source"])
    cleanup = _paths(data.get("cleanup_files", []), "cleanup_files", MAX_CLEANUP_FILES)
    if cleanup and "launchers_and_icons" not in steps:
        raise PlanRejected("Launcher files are named but their cleanup step is not ticked.")
    return Plan(action, data["source"], mode, items, (), _fingerprint(data), steps,
                _user_data(data.get("user_data", [])), cleanup_files=cleanup,
                left_behind=_left_behind(data.get("left_behind", []), steps))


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


def _steps(value, source: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(n not in STEPS[source] for n in value) or len(set(value)) != len(value):
        raise PlanRejected("The plan's steps are not a list of known cleanup steps.")
    return tuple(value)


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


def _left_behind(value, steps: tuple[str, ...]) -> tuple[tuple[str, str, str], ...]:
    """Only the shape here: the helper acts on an entry only if its own scan finds it too."""
    if not isinstance(value, list) or len(value) > MAX_LEFT_BEHIND:
        raise PlanRejected("The plan's left_behind must be a list of entries.")
    for entry in value:
        if not (isinstance(entry, list) and len(entry) == 3 and all(isinstance(s, str) for s in entry)
                and entry[0] in LEFT_BEHIND_KINDS and entry[1].startswith("/")
                and "\0" not in entry[1] + entry[2] and len(entry[1]) <= 4096 and len(entry[2]) <= 4096):
            raise PlanRejected("The plan's left_behind contains something that is not an entry.")
    entries = tuple((k, p, d) for k, p, d in value)
    if len(set(entries)) != len(entries):
        raise PlanRejected("The plan's left_behind repeats an entry.")
    if entries and LEFT_BEHIND_STEP not in steps:
        raise PlanRejected("Left-behind Entries are named but their cleanup step is not ticked.")
    return entries


def _old_revisions(value) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, list) or len(value) > MAX_OLD_REVISIONS:
        raise PlanRejected("The plan's old_revisions must be a list of snap revisions.")
    pairs = []
    for pair in value:
        if not (isinstance(pair, list) and len(pair) == 2
                and all(isinstance(s, str) for s in pair)
                and SNAP_NAME_RE.fullmatch(pair[0]) and SNAP_REVISION_RE.fullmatch(pair[1])):
            raise PlanRejected("The plan's old_revisions contains something that is not a snap revision.")
        pairs.append((pair[0], pair[1]))
    if len(set(pairs)) != len(pairs):
        raise PlanRejected("The plan's old_revisions repeats a revision.")
    return tuple(pairs)


def _refs(value) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 1 or not all(isinstance(r, str) and REF_RE.fullmatch(r) for r in value):
        raise PlanRejected("The plan's items contains something that is not a Flatpak ref.")
    return tuple(value)


def _names(value, field: str, limit: int = 1, snap: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > limit:
        raise PlanRejected(f"The plan's {field} must be a short list of package names.")
    for name in value:
        if not isinstance(name, str) or not (SNAP_NAME_RE if snap else NAME_RE).fullmatch(name):
            raise PlanRejected(f"The plan's {field} contains something that is not a package name.")
    if len(set(value)) != len(value):
        raise PlanRejected(f"The plan's {field} repeats a package name.")
    return tuple(value)


def encode_event(event: str, **fields) -> bytes:
    return json.dumps({"event": event, **fields}).encode() + b"\n"
