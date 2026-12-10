"""A snap Reinstall in the helper: read snapd and the store again, POST the install, verify, then
restore the backup snapshot if the plan ticked it and snapd still has it.

Like snap_removal.py, snapd does the changing: the helper POSTs to its REST API as root and
polls the async change. In test mode it talks only to the fake snapd named by
KARMEL_HELPER_TEST_SNAPD, never the real socket.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from karmel.backends.snap import SNAPD_SOCKET, SnapBackend
from karmel.core.reinstall import reinstall_fingerprint
from karmel.helper.channel import Channel
from karmel.helper.main import _cancelled, _finish, _step
from karmel.helper.protocol import Exit, Plan, PlanRejected
from karmel.helper.reinstall import CHANGED, check_offer
from karmel.helper.snap_removal import CHANGE_CONFLICT, TEST_SNAPD_VAR, _UNREADABLE
from karmel.helper.snapd_client import SnapdClient, SnapdError
from karmel.history import HistoryEntry, HistoryWriter


def reinstall_snap(plan: Plan, entry: HistoryEntry, details: dict, channel: Channel, history: HistoryWriter,
                   test_root: Path | None, environ: Mapping[str, str]) -> Exit:
    if test_root:  # never falls back to the real socket: unset means "no snapd here"
        socket = Path(environ.get(TEST_SNAPD_VAR) or test_root / "run/snapd.socket")
    else:
        socket = Path(SNAPD_SOCKET)
    backend = SnapBackend(socket)
    snapd = SnapdClient(socket, 0.01 if test_root else 0.5)  # ponytail: a poll costs nothing next to an install
    name = plan.items[0]
    channel.emit("phase", phase="preparing", cancellable=True)

    try:  # the helper's own fresh read: not installed, still in the store, snapshot still held
        offer = backend.offer(name, details)
    except _UNREADABLE:
        raise PlanRejected("snapd is not answering, so no snap can be installed.") from None
    check_offer(entry, offer)
    if reinstall_fingerprint(name, "snap", offer) != plan.fingerprint:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    if channel.cancel_requested():
        return _cancelled(channel, history)

    # From here the system changes; cancel is refused until the step finishes.
    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()
    started = False
    try:  # classic and devmode only as the snap was installed before: the offer refused any other change
        change = snapd.install(name, offer.where, classic=details.get("confinement") == "classic",
                               devmode=bool(details.get("devmode")))
        started = True
        snapd.wait(change, lambda done, total: channel.emit("progress", done=done, total=total))
    except SnapdError as error:
        if not started and error.kind == CHANGE_CONFLICT:
            reason = "Another program is installing or removing software."
            history.finish("failed", f"{reason} {_state(backend, name)}")
            return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=_state(backend, name))
        return _failed(channel, history, backend, name, f"The installation did not finish: {error}", started)
    except (OSError, ValueError) as error:  # snapd stopped answering: the outcome is unknown
        return _failed(channel, history, backend, name, f"snapd stopped answering: {error}", started,
                       Exit.INTERRUPTED if started else Exit.FAILED)

    channel.emit("phase", phase="verifying", cancellable=False)  # success only once snapd lists the snap
    if _installed(backend, name) is not True:
        return _failed(channel, history, backend, name,
                       f"The installation finished but {name} is not installed.", True)
    _step(channel, history, "install", "done")
    note = _restore_snapshot(plan, offer.snapshot, name, snapd, channel, history)
    history.finish("done", note)  # a failed restore does not undo the installation
    return _finish(channel, Exit.OK, "done", f"Reinstalled. {note}".strip(), installed=[name],
                   restored=bool(plan.restore_snapshot and not note))


def _restore_snapshot(plan: Plan, snapshot: int, name: str, snapd: SnapdClient, channel: Channel,
                      history: HistoryWriter) -> str:
    """The ticked "restore the backup snapshot" step. Returns why it failed, or "" for done/not ticked."""
    if not plan.restore_snapshot:
        return ""
    try:
        snapd.wait(snapd.restore(snapshot, name), lambda done, total: channel.emit("progress", done=done, total=total))
    except (SnapdError, OSError, ValueError) as error:
        reason = f"The backup could not be restored: {error}"
        _step(channel, history, "restore_snapshot", "failed", reason=reason)
        return reason
    _step(channel, history, "restore_snapshot", "done")
    return ""


def _failed(channel: Channel, history: HistoryWriter, backend: SnapBackend, name: str, reason: str,
            started: bool, code: Exit = Exit.FAILED) -> Exit:
    if started:
        _step(channel, history, "install", "failed")
    state = _state(backend, name)
    history.finish("interrupted" if code is Exit.INTERRUPTED else "failed", f"{reason} {state}")
    return _finish(channel, code, "interrupted" if code is Exit.INTERRUPTED else "failed", reason, state=state)


def _installed(backend: SnapBackend, name: str) -> bool | None:
    """Whether snapd lists the snap; None when snapd cannot be read."""
    try:
        return any(i.name == name for i in backend.list_items())
    except _UNREADABLE:
        return None


def _state(backend: SnapBackend, name: str) -> str:
    present = _installed(backend, name)
    if present is None:
        return f"The state of {name} could not be read."
    return f"{name} is installed." if present else f"{name} was not installed."
