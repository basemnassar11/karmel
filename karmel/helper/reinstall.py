"""The Reinstall Operation inside the helper (ADR 0001): the same discipline as a Removal.

Validate (the plan names a finished removal in the History, and that item is not installed),
read the Source again (it must still offer the item), compare the Preview's fingerprint,
change the system, verify, and record each step. The History record, not the plan, says
where the item came from: its version, snap channel, Flatpak remote and installation.

APT is here; the snap and Flatpak paths are reinstall_snap.py and reinstall_flatpak.py.
"""

from __future__ import annotations

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.core.reinstall import reinstall_fingerprint
from karmel.helper import apt_install
from karmel.helper.apt_system import LockBusy, NotStarted
from karmel.helper.ops import CHANGED, Run, cancelled, finish, step
from karmel.helper.protocol import Exit
from karmel.helper.reinstall_flatpak import reinstall_flatpak
from karmel.helper.reinstall_record import check_offer, reinstall_details, removal_record
from karmel.helper.reinstall_snap import reinstall_snap
from karmel.history import HistoryEntry


def reinstall(run: Run) -> Exit:
    plan = run.plan
    entry = removal_record(plan, run.test_root)
    details = reinstall_details(entry)
    run.history.details["reinstall_of"] = plan.history
    if plan.source == "snap":
        return reinstall_snap(run, entry, details)
    if plan.source == "flatpak":
        return reinstall_flatpak(run, entry, details)
    return _reinstall_apt(run, entry, details)


def _reinstall_apt(run: Run, entry: HistoryEntry, details: dict) -> Exit:
    plan, system, channel, history = run.plan, run.system, run.channel, run.history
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
        return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)
    if problem := describe_problem(system.root):
        reason = "The package system is not in a state to change safely. Nothing was changed."
        history.finish("failed", f"{reason} {problem}")
        return finish(channel, Exit.REFUSED, "broken", reason, state=problem)
    if reinstall_fingerprint(name, "apt", offer) != plan.fingerprint:
        return finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    if channel.cancel_requested():
        return cancelled(channel, history)

    channel.emit("phase", phase="downloading", cancellable=True)
    progress = lambda done, total: channel.emit("progress", done=done, total=total)  # noqa: E731
    try:
        apt_install.download(system, name, expected, progress, channel.cancel_requested)
    except apt_install.Cancelled:
        return cancelled(channel, history)
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)
    except NotStarted:
        return finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    except Exception as error:  # nothing has been installed yet
        reason = f"The download did not finish: {error}. Nothing was changed."
        history.finish("failed", reason)
        return finish(channel, Exit.FAILED, "failed", reason, state="Nothing was installed.")
    if channel.cancel_requested():
        return cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()  # from here on, a record on disk says the system may be changing
    try:
        apt_install.install(system, name, expected, progress)
    except LockBusy:
        reason = "Another program is installing or removing software."
        state = _state(backend, expected)
        history.finish("failed", f"{reason} {state}")
        return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state)
    except NotStarted:
        history.finish("failed", CHANGED)
        return finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    except Exception as error:
        reason = f"The installation did not finish: {error}"
        step(channel, history, "install", "failed")
        state = _state(backend, expected)
        history.finish("interrupted", f"{reason} {state}")
        return finish(channel, Exit.INTERRUPTED, "interrupted", reason, state=state)

    channel.emit("phase", phase="verifying", cancellable=False)  # success only once it is really installed
    if left := expected - set(backend.installed_items(expected)):
        reason = f"The installation finished but {', '.join(sorted(left))} is not installed."
        state = _state(backend, expected)
        step(channel, history, "install", "failed")
        history.finish("failed", f"{reason} {state}")
        return finish(channel, Exit.FAILED, "failed", reason, state=state)
    step(channel, history, "install", "done")
    try:  # the item is the user's own; what came with it is installed automatically
        apt_install.mark(system, name, sorted(offer.dependencies))
    except Exception as error:  # the item is installed whatever this does
        step(channel, history, "mark_automatic", "failed", reason=str(error))
    else:
        step(channel, history, "mark_automatic", "done", cleaned=offer.dependencies)
    history.finish("done")
    return finish(channel, Exit.OK, "done", "Reinstalled.", installed=sorted(expected),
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
