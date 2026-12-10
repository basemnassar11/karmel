"""The wire format between the window and the helper: the plan in, JSON lines out.

Pure data, no I/O and no python-apt, so the window imports it too. The helper
trusts nothing here until parse_plan has accepted it: stdin is attacker-controlled
(any local user can run pkexec with any bytes), and this is the first gate.
"""

from __future__ import annotations

import enum
import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from karmel.core.fingerprint import fingerprint
from karmel.core.model import CleanupKind, Preview, RemovalMode, Source
from karmel.core.repair import RepairPreview
from karmel.helper.plan_fields import (  # noqa: F401  (re-exported: the window and the tests import them from here)
    APT_STEPS, FILE_STEPS, FLATPAK_STEPS, LEFT_BEHIND_KINDS, LEFT_BEHIND_STEP, MAX_CLEANUP_FILES, MAX_KEPT,
    MAX_LEFT_BEHIND, MAX_OLD_REVISIONS, MAX_USER_DATA, NAME_RE, REF_RE, SNAP_NAME_RE, SNAP_REVISION_RE, SNAP_STEPS,
    STEPS, PlanRejected, _fingerprint, _left_behind, _names, _old_revisions, _paths, _refs, _steps, _user_data)

if TYPE_CHECKING:
    from karmel.core.system_cleanup import CleanupPreview

# One polkit action per Operation kind; the plan must name the one polkit authorised.
ACTIONS = ("remove", "cleanup", "reinstall", "repair")
IMPLEMENTED = ("remove", "reinstall", "repair", "cleanup")
PLAN_VERSION = 1
MAX_PLAN_BYTES = 128 * 1024
# An AppImage or Manual Install plan names its item by absolute path (items[0]), not by name.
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


SOURCES = ("apt", "snap", "flatpak", *FILE_SOURCES)
_KEYS = {"version", "action", "source", "mode", "items", "mark_explicit", "fingerprint", "old_revisions", "steps"}
# user_data, cleanup_files and left_behind absent mean none; per_user is for Flatpak only;
# history and restore_snapshot are a Reinstall's.
_OPTIONAL_KEYS = {"user_data", "per_user", "cleanup_files", "left_behind", "history", "restore_snapshot"}
_MODES = {m.name.lower(): m for m in RemovalMode}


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
    old = _old_revisions_ticked(preview.cleanup_steps, ticked_steps)
    files = {}
    if source in (Source.APPIMAGE, Source.MANUAL):
        launchers = CleanupKind.LAUNCHERS_AND_ICONS in ticked_steps
        files = {"items": (str(preview.files[0].path),),
                 "cleanup_files": tuple(str(f.path) for f in preview.cleanup_files) if launchers else ()}
    confirmed = _left_behind_ticked(preview.cleanup_steps, ticked_steps)
    return Plan(**{
        "action": "remove", "source": source.name.lower(), "mode": preview.mode,
        "items": (preview.item.flatpak.ref if flatpak else preview.item.name,),
        "mark_explicit": preview.mark_explicit,
        "fingerprint": fingerprint(preview.item, preview.mode, preview), "old_revisions": old,
        "steps": tuple(n for n in STEPS[source.name.lower()] if n in names),
        "user_data": tuple(str(p) for p in user_data), "left_behind": confirmed,
        "per_user": flatpak and preview.item.flatpak.per_user, **files,
    })


def _old_revisions_ticked(steps, ticked: Collection[CleanupKind]) -> tuple[tuple[str, str], ...]:
    return tuple((e.name, e.revision) for step in steps
                 if step.kind is CleanupKind.OLD_SNAP_REVISIONS and step.ticked and step.kind in ticked
                 for e in step.entries)


def _left_behind_ticked(steps, ticked: Collection[CleanupKind]) -> tuple[tuple[str, str, str], ...]:
    return tuple(dict.fromkeys(  # a mime type listed in two groups is one entry to the helper
        (e.left_behind.kind.name, str(e.left_behind.path), e.left_behind.detail)
        for step in steps if step.kind is CleanupKind.LEFT_BEHIND and step.kind in ticked
        for e in step.entries if e.left_behind))


def plan_from_cleanup(preview: CleanupPreview, ticked_steps: Collection[CleanupKind] | None = None) -> Plan:
    """The plan for a confirmed "Clean up system" Preview: no items, the ticked steps (the Preview's
    own defaults when ticked_steps is None) with their snap revisions and Left-behind Entries."""
    if ticked_steps is None:
        ticked_steps = [s.kind for s in preview.steps if s.ticked]
    names = {k.name.lower() for k in ticked_steps}
    return Plan("cleanup", "system", RemovalMode.REMOVE, (), (), preview.fingerprint,
                tuple(n for n in STEPS["system"] if n in names),
                old_revisions=_old_revisions_ticked(preview.steps, ticked_steps),
                left_behind=_left_behind_ticked(preview.steps, ticked_steps))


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
    if action == "cleanup":
        return _cleanup_plan(data)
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


def _cleanup_plan(data: dict) -> Plan:
    """"Clean up system": no item, nothing to keep, every step by name; the helper reads each
    Source again and acts only on what the fingerprint says the Preview showed."""
    if (data["source"] != "system" or data["mode"] != "remove" or data["items"] != [] or data["mark_explicit"] != []
            or {"user_data", "per_user", "cleanup_files"} & set(data)):
        raise PlanRejected("A system cleanup names no items.")
    steps = _steps(data["steps"], "system")
    old_revisions = _old_revisions(data["old_revisions"])
    if old_revisions and "old_snap_revisions" not in steps:
        raise PlanRejected("Old revisions are named but their cleanup step is not ticked.")
    return Plan("cleanup", "system", RemovalMode.REMOVE, (), (), _fingerprint(data), steps,
                old_revisions=old_revisions, left_behind=_left_behind(data.get("left_behind", []), steps))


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


def encode_event(event: str, **fields) -> bytes:
    return json.dumps({"event": event, **fields}).encode() + b"\n"
