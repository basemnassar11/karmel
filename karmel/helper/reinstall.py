"""The Reinstall Operation inside the helper (ADR 0001): the same discipline as a Removal.

Validate (the plan names a finished removal in the History, and that item is not installed),
read the Source again (it must still offer the item), compare the Preview's fingerprint,
change the system, verify, and record each step. The History record, not the plan, says
where the item came from: its version, snap channel, Flatpak remote and installation.

APT is here; the snap and Flatpak paths are reinstall_snap.py and reinstall_flatpak.py.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.core.reinstall import blocked_reason, refusal, reinstall_fingerprint
from karmel.helper import apt_install
from karmel.helper.apt_system import AptSystem, LockBusy, NotStarted
from karmel.helper.channel import Channel
from karmel.helper.main import UserSide, _cancelled, _finish, _step
from karmel.helper.protocol import Exit, Plan, PlanRejected
from karmel.history import HistoryEntry, HistoryWriter, history_path, read_history

CHANGED = "The system changed since the Preview. Nothing was changed."
# What the History may tell us to pass on to snapd and libflatpak: checked, since it ends up in a URL or an argument.
_CHANNEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*(/[A-Za-z0-9][A-Za-z0-9._\-]*){0,2}")
_REMOTE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
_CONFINEMENTS = ("strict", "classic", "devmode")


def reinstall(plan: Plan, system: AptSystem, channel: Channel, history: HistoryWriter, user: UserSide,
              test_root: Path | None, environ: Mapping[str, str]) -> Exit:
    entry = _removal_record(plan, test_root)
    details = _details(entry)
    history.details["reinstall_of"] = plan.history
    if plan.source == "snap":
        from karmel.helper.reinstall_snap import reinstall_snap  # here: they use this module's helpers

        return reinstall_snap(plan, entry, details, channel, history, test_root, environ)
    if plan.source == "flatpak":
        from karmel.helper.reinstall_flatpak import reinstall_flatpak

        return reinstall_flatpak(plan, entry, details, channel, history, user, test_root, environ)
    return _reinstall_apt(plan, entry, details, system, channel, history)


def _removal_record(plan: Plan, test_root: Path | None) -> HistoryEntry:
    """The finished removal the plan names, which must be of exactly this item from this Source."""
    entry = next((e for e in read_history(history_path(test_root)) if e.id == plan.history), None)
    if entry is None or entry.source != plan.source or entry.items != plan.items:
        raise PlanRejected("The History has no such removal, so there is nothing to reinstall.")
    if reason := blocked_reason(entry):
        raise PlanRejected(reason)
    if plan.source == "flatpak" and bool(entry.details.get("per_user")) != plan.per_user:
        raise PlanRejected("The plan names a different Flatpak installation from the one it was removed from.")
    return entry


def _details(entry: HistoryEntry) -> dict:
    """The History's facts, kept only if they are well formed (anything else is dropped)."""
    raw = entry.details
    details: dict = {k: raw[k] for k in ("version", "build") if isinstance(raw.get(k), str)}
    if isinstance(raw.get("channel"), str) and (not raw["channel"] or _CHANNEL_RE.fullmatch(raw["channel"])):
        details["channel"] = raw["channel"]
    if raw.get("confinement") in _CONFINEMENTS:
        details["confinement"] = raw["confinement"]
    if raw.get("devmode") is True:
        details["devmode"] = True
    if entry.source == "flatpak":
        if not (isinstance(raw.get("origin"), str) and _REMOTE_RE.fullmatch(raw["origin"])):
            raise PlanRejected("The History does not say which remote this Flatpak came from.")
        details |= {"origin": raw["origin"], "per_user": bool(raw.get("per_user"))}
    return details


def check_offer(entry: HistoryEntry, offer) -> None:
    """Not installed now, still offered, installable: or the plan is refused, nothing changed."""
    if reason := refusal(entry, offer):
        raise PlanRejected(reason)


def _reinstall_apt(plan: Plan, entry: HistoryEntry, details: dict, system: AptSystem,
                   channel: Channel, history: HistoryWriter) -> Exit:
    name = plan.items[0]
    backend = AptBackend(system.root)
    channel.emit("phase", phase="preparing", cancellable=True)
    offer = backend.offer(name, details)  # the helper's own fresh read of what APT offers
    check_offer(entry, offer)
    expected = {name, *offer.dependencies}
    try:  # the lock first: another program mid-install looks like an interrupted dpkg
        system.probe_lock()
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)
    if problem := describe_problem(system.root):
        reason = "The package system is not in a state to change safely. Nothing was changed."
        history.finish("failed", f"{reason} {problem}")
        return _finish(channel, Exit.REFUSED, "broken", reason, state=problem)
    if reinstall_fingerprint(name, "apt", offer) != plan.fingerprint:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    if channel.cancel_requested():
        return _cancelled(channel, history)

    channel.emit("phase", phase="downloading", cancellable=True)
    progress = lambda done, total: channel.emit("progress", done=done, total=total)  # noqa: E731
    try:
        apt_install.download(system, name, expected, progress, channel.cancel_requested)
    except apt_install.Cancelled:
        return _cancelled(channel, history)
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)
    except NotStarted:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    except Exception as error:  # nothing has been installed yet
        reason = f"The download did not finish: {error}. Nothing was changed."
        history.finish("failed", reason)
        return _finish(channel, Exit.FAILED, "failed", reason, state="Nothing was installed.")
    if channel.cancel_requested():
        return _cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()  # from here on, a record on disk says the system may be changing
    try:
        apt_install.install(system, name, expected, progress)
    except LockBusy:
        reason = "Another program is installing or removing software."
        state = _state(backend, expected)
        history.finish("failed", f"{reason} {state}")
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state)
    except NotStarted:
        history.finish("failed", CHANGED)
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    except Exception as error:
        reason = f"The installation did not finish: {error}"
        _step(channel, history, "install", "failed")
        state = _state(backend, expected)
        history.finish("interrupted", f"{reason} {state}")
        return _finish(channel, Exit.INTERRUPTED, "interrupted", reason, state=state)

    channel.emit("phase", phase="verifying", cancellable=False)  # success only once it is really installed
    if left := expected - set(backend.installed_items(expected)):
        reason = f"The installation finished but {', '.join(sorted(left))} is not installed."
        state = _state(backend, expected)
        _step(channel, history, "install", "failed")
        history.finish("failed", f"{reason} {state}")
        return _finish(channel, Exit.FAILED, "failed", reason, state=state)
    _step(channel, history, "install", "done")
    try:  # the item is the user's own; what came with it is installed automatically
        apt_install.mark(system, name, sorted(offer.dependencies))
    except Exception as error:  # the item is installed whatever this does
        _step(channel, history, "mark_automatic", "failed", reason=str(error))
    else:
        _step(channel, history, "mark_automatic", "done", cleaned=offer.dependencies)
    history.finish("done")
    return _finish(channel, Exit.OK, "done", "Reinstalled.", installed=sorted(expected),
                   marked_automatic=sorted(offer.dependencies))


def _state(backend: AptBackend, expected: set[str]) -> str:
    """Where the system stands, in plain words, for a result that is not a success."""
    try:
        have = sorted(backend.installed_items(expected))
    except Exception:
        return "The state of the packages could not be read; run Repair."
    if not have:
        return "Nothing was installed."
    if len(have) == len(expected):
        return "Everything was installed."
    return f"Partly installed. Installed: {', '.join(have)}."
