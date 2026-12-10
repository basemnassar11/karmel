"""The wire format between the window and the helper: the plan in, JSON lines out.

Pure data, no I/O and no python-apt, so the window imports it too. The helper
trusts nothing here until parse_plan has accepted it: stdin is attacker-controlled
(any local user can run pkexec with any bytes), and this is the first gate.
"""

from __future__ import annotations

import enum
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from karmel.core.fingerprint import fingerprint
from karmel.core.model import Preview, RemovalMode, Source
from karmel.core.repair import RepairPreview

# One polkit action per Operation kind; the plan must name the one polkit authorised.
ACTIONS = ("remove", "cleanup", "reinstall", "repair")
IMPLEMENTED = ("remove", "repair")
PLAN_VERSION = 1
MAX_PLAN_BYTES = 128 * 1024
MAX_KEPT = 500
MAX_USER_DATA = 50  # ticked Leftover User Data folders in one plan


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
_OPTIONAL_KEYS = {"user_data", "per_user"}  # user_data absent means none; per_user is for Flatpak only
# A Flatpak ref: app/<id>/<arch>/<branch> or runtime/<name>/<arch>/<branch>; no slash, space or leading dash in a part.
REF_RE = re.compile(r"(app|runtime)/[A-Za-z0-9][A-Za-z0-9_.\-]{0,254}/[A-Za-z0-9_\-]{1,32}/[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}")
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
    per_user: bool = False  # Flatpak only: the item lives in the user installation

    def to_dict(self) -> dict:
        extra = {"user_data": list(self.user_data)} if self.user_data else {}
        if self.source == "flatpak":
            extra["per_user"] = self.per_user
        return {
            "version": PLAN_VERSION, "action": self.action, "source": self.source,
            "mode": self.mode.name.lower(), "items": list(self.items),
            "mark_explicit": list(self.mark_explicit), "fingerprint": self.fingerprint, **extra,
        }

    def to_line(self) -> bytes:
        return json.dumps(self.to_dict()).encode() + b"\n"


def plan_from_preview(preview: Preview, user_data: Iterable[Path] = ()) -> Plan:
    """The plan for a confirmed Preview: the item, the unticked dependencies, the fingerprint,
    and the Leftover User Data the user left ticked (none by default: never silent)."""
    if preview.item.source is Source.FLATPAK:
        facts = preview.item.flatpak
        return Plan(
            action="remove", source="flatpak", mode=preview.mode, items=(facts.ref,), mark_explicit=(),
            fingerprint=fingerprint(preview.item, preview.mode, preview),
            user_data=tuple(str(p) for p in user_data), per_user=facts.per_user)
    if preview.item.source is not Source.APT:
        raise ValueError("only APT and Flatpak Removals reach the helper in this version")
    return Plan(
        action="remove", source="apt", mode=preview.mode, items=(preview.item.name,),
        mark_explicit=preview.mark_explicit,
        fingerprint=fingerprint(preview.item, preview.mode, preview),
        user_data=tuple(str(p) for p in user_data),
    )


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
    if data["source"] not in ("apt", "flatpak"):
        raise PlanRejected("Only APT packages and Flatpaks can be removed in this version.")
    mode = _MODES.get(data["mode"]) if isinstance(data["mode"], str) else None
    if mode is None:
        raise PlanRejected("The removal mode is not one of the known modes.")
    if data["source"] == "flatpak":
        return _flatpak_plan(data, action, mode)
    if "per_user" in data:
        raise PlanRejected("Only a Flatpak plan says which installation it is for.")
    if action == "repair":
        if data["mode"] != "remove" or data["items"] != [] or data["mark_explicit"] != [] or "user_data" in data:
            raise PlanRejected("A repair names no items.")
        return Plan(action, "apt", mode, (), (), _fingerprint(data))
    items = _names(data["items"], "items")
    if len(items) != 1:
        raise PlanRejected("A removal names exactly one item.")
    kept = _names(data["mark_explicit"], "mark_explicit", limit=MAX_KEPT)
    if items[0] in kept:
        raise PlanRejected("The item being removed cannot also be kept.")
    return Plan(action, "apt", mode, items, kept, _fingerprint(data), _user_data(data.get("user_data", [])))


def _flatpak_plan(data: dict, action: str, mode: RemovalMode) -> Plan:
    """A Flatpak Removal: one ref, whether it is in the user installation, no kept dependencies."""
    refs = data["items"]
    if action != "remove" or not isinstance(refs, list) or len(refs) != 1 or data["mark_explicit"] != []:
        raise PlanRejected("A Flatpak removal names exactly one ref and keeps nothing.")
    if not isinstance(refs[0], str) or not REF_RE.fullmatch(refs[0]):
        raise PlanRejected("The plan's items contains something that is not a Flatpak ref.")
    if type(data.get("per_user")) is not bool:
        raise PlanRejected("The plan does not say which Flatpak installation it is for.")
    return Plan(action, "flatpak", mode, (refs[0],), (), _fingerprint(data),
                _user_data(data.get("user_data", [])), data["per_user"])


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
