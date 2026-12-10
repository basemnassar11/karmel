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

from karmel.core.fingerprint import fingerprint
from karmel.core.model import CleanupKind, Preview, RemovalMode, Source
from karmel.core.repair import RepairPreview

# One polkit action per Operation kind; the plan must name the one polkit authorised.
ACTIONS = ("remove", "cleanup", "reinstall", "repair")
IMPLEMENTED = ("remove", "repair")
PLAN_VERSION = 1
MAX_PLAN_BYTES = 128 * 1024
MAX_KEPT = 500
# The Cleanup Steps an APT Removal can run, in the order they run (a step's wire name is its kind's).
APT_STEPS = tuple(k.name.lower() for k in (
    CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE))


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
_KEYS = {"version", "action", "source", "mode", "items", "mark_explicit", "fingerprint", "steps"}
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
    steps: tuple[str, ...] = ()  # the ticked Cleanup Steps, by wire name (APT_STEPS)

    def to_dict(self) -> dict:
        return {
            "version": PLAN_VERSION, "action": self.action, "source": self.source,
            "mode": self.mode.name.lower(), "items": list(self.items),
            "mark_explicit": list(self.mark_explicit), "fingerprint": self.fingerprint,
            "steps": list(self.steps),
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


def plan_from_preview(preview: Preview, ticked: Iterable[CleanupKind] = ()) -> Plan:
    """The plan for a confirmed Preview: the item, the unticked dependencies, the fingerprint,
    and the ticked Cleanup Steps (those the helper cannot run for this Source are left out)."""
    if preview.item.source is not Source.APT:
        raise ValueError("only APT Removals reach the helper in this version")
    return Plan(
        action="remove", source="apt", mode=preview.mode, items=(preview.item.name,),
        mark_explicit=preview.mark_explicit,
        fingerprint=fingerprint(preview.item, preview.mode, preview),
        steps=tuple(n for n in APT_STEPS if n in {k.name.lower() for k in ticked}),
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
    if not isinstance(data, dict) or set(data) != _KEYS:
        raise PlanRejected("The plan does not have exactly the expected fields.")
    if type(data["version"]) is not int or data["version"] != PLAN_VERSION:
        raise PlanRejected("The plan is for a different version of Karmel.")
    action = data["action"]
    if action != argv_action:
        raise PlanRejected("The plan does not match the action that was approved.")
    if action not in IMPLEMENTED:
        raise PlanRejected(f"The action {action!r} is not available in this version.")
    if data["source"] != "apt":
        raise PlanRejected("Only APT packages can be removed in this version.")
    mode = _MODES.get(data["mode"]) if isinstance(data["mode"], str) else None
    if mode is None:
        raise PlanRejected("The removal mode is not one of the known modes.")
    if action == "repair":
        if data["mode"] != "remove" or data["items"] != [] or data["mark_explicit"] != [] or data["steps"] != []:
            raise PlanRejected("A repair names no items.")
        return Plan(action, "apt", mode, (), (), _fingerprint(data))
    items = _names(data["items"], "items")
    if len(items) != 1:
        raise PlanRejected("A removal names exactly one item.")
    kept = _names(data["mark_explicit"], "mark_explicit", limit=MAX_KEPT)
    if items[0] in kept:
        raise PlanRejected("The item being removed cannot also be kept.")
    return Plan(action, "apt", mode, items, kept, _fingerprint(data), _steps(data))


def _fingerprint(data: dict) -> str:
    digest = data["fingerprint"]
    if not isinstance(digest, str) or not FINGERPRINT_RE.fullmatch(digest):
        raise PlanRejected("The plan's fingerprint is malformed.")
    return digest


def _steps(data: dict) -> tuple[str, ...]:
    steps = data["steps"]
    if not isinstance(steps, list) or any(n not in APT_STEPS for n in steps) or len(set(steps)) != len(steps):
        raise PlanRejected("The plan's steps are not a list of known cleanup steps.")
    return tuple(steps)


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
