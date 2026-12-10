"""A snap Removal in the helper: validate, read snapd again, POST the removal, verify (ADR 0003).

The same shape as the APT path in main.py, but snapd does the changing: the helper POSTs
to its REST API as root and polls the async change. "Remove" keeps snapd's backup
snapshot; "Remove completely" sends purge, which keeps none. The ticked Cleanup Step then
removes each old revision of other snaps on its own, never one that is active.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from karmel.backends.snap import SNAPD_SOCKET, SnapBackend
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.core.model import CleanupKind, RemovalMode
from karmel.helper.channel import Channel
from karmel.helper.left_behind_cleanup import snap_footprint
from karmel.helper.protocol import LEFT_BEHIND_STEP, SNAP_STEPS, Exit, Plan, PlanRejected, StepResult
from karmel.helper.snapd_client import SnapdClient, SnapdError
from karmel.helper.user_files import UnsafePath, check_leftover_path
from karmel.history import HistoryWriter
from karmel.machine_facts import read_machine_facts

if TYPE_CHECKING:
    from karmel.helper.main import UserSide

TEST_SNAPD_VAR = "KARMEL_HELPER_TEST_SNAPD"  # test mode only: the fake snapd's socket
CHANGE_CONFLICT = "snap-change-conflict"  # snapd is busy with another change
STEP_OLD_REVISIONS = CleanupKind.OLD_SNAP_REVISIONS.value
_UNREADABLE = (OSError, ValueError, KeyError, SnapdError)  # snapd absent, or not answering sensibly


def snap_socket(test_root: Path | None, environ: Mapping[str, str]) -> Path:
    """snapd's socket; in test mode never the real one: unset means "no snapd here"."""
    if test_root:
        return Path(environ.get(TEST_SNAPD_VAR) or test_root / "run/snapd.socket")
    return Path(SNAPD_SOCKET)


def remove_snap(plan: Plan, channel: Channel, history: HistoryWriter, test_root: Path | None,
                environ: Mapping[str, str], user: UserSide) -> Exit:
    # main.py owns the shared result and step plumbing; imported here to avoid a cycle.
    from karmel.helper.main import TRASH_NOTE, _cancelled, _finish, _step, _trash_user_data, run_left_behind

    socket = snap_socket(test_root, environ)
    root = test_root or Path("/")
    backend = SnapBackend(socket)
    # ponytail: a poll every 0.5 s costs nothing next to a removal; tests poll fast.
    snapd = SnapdClient(socket, 0.01 if test_root else 0.5)
    name = plan.items[0]
    channel.emit("phase", phase="preparing", cancellable=True)

    # The helper's own fresh read: the snap must be installed, and nothing may use it.
    try:
        item = next((i for i in backend.list_items() if i.name == name), None)
        sim = backend.simulate(item, plan.mode) if item else None
    except _UNREADABLE:
        raise PlanRejected("snapd is not answering, so no snap can be removed.") from None
    if item is None:
        raise PlanRejected(f"{name} is not installed.")
    history.details.update(  # what a Reinstall needs to put it back from the same channel
        version=item.version, build=item.version, channel=item.channel,
        confinement=item.snap.confinement, devmode=item.snap.devmode)
    names = {item.name, *item.launcher_ids, *item.wm_classes}
    try:  # text only: the helper reads nothing in the user's home as root
        user_data = [check_leftover_path(text, user.home, names) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    if any(p == user.home / "snap" / name for p in user_data):  # ADR 0003: snapd handles it
        raise PlanRejected(f"~/snap/{name} is removed by snapd, not by Karmel.")
    if hits := protected.check((item,), read_machine_facts(root, environ={})):
        raise PlanRejected(f"This would remove something the computer needs: {hits[0].item.name}.")
    if sim.used_by:
        raise PlanRejected(
            f"{name} provides content that {', '.join(sim.used_by)} use. They would stop working.")
    # Only revisions snapd reports as disabled right now can go; an active one never can.
    disabled = {(e.name, e.revision) for e in sim.old_revisions}
    if fingerprint(item, plan.mode, sim) != plan.fingerprint or not set(plan.old_revisions) <= disabled:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed",
                       "The system changed since the Preview. Nothing was changed.")
    if channel.cancel_requested():
        return _cancelled(channel, history)

    # From here the system changes; cancel is refused until the step finishes.
    channel.emit("phase", phase="changing", cancellable=False)
    free_before = _free(root)
    footprint = snap_footprint(name, item.launcher_ids)
    history.begin()
    started = False
    try:
        change = snapd.remove(name, purge=plan.mode is RemovalMode.REMOVE_COMPLETELY)
        started = True
        snapd.wait(change, lambda done, total: channel.emit("progress", done=done, total=total))
    except SnapdError as error:
        if not started and error.kind == CHANGE_CONFLICT:
            reason = "Another program is installing or removing software."
            state = _state(backend, name)
            history.finish("failed", f"{reason} {state}")
            return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state)
        return _failed(channel, history, backend, name, f"The removal did not finish: {error}", started)
    except (OSError, ValueError) as error:  # snapd stopped answering: the outcome is unknown
        return _failed(channel, history, backend, name, f"snapd stopped answering: {error}",
                       started, Exit.INTERRUPTED if started else Exit.FAILED)

    # Success only once snapd really no longer lists the snap.
    channel.emit("phase", phase="verifying", cancellable=False)
    freed = max(_free(root) - free_before, 0)
    if _installed(backend, name) is not False:
        reason = f"The removal finished but {name} is still installed."
        _step(channel, history, "remove", "failed", freed)
        state = _state(backend, name)
        history.finish("failed", f"{reason} {state}", freed)
        return _finish(channel, Exit.FAILED, "failed", reason, state=state)
    _step(channel, history, "remove", "done", freed)

    problems = _remove_old_revisions(plan, channel, history, snapd, root)
    steps = []
    if LEFT_BEHIND_STEP in plan.steps:
        steps.append(run_left_behind(plan, footprint, root, user, channel, history))
    total = max(_free(root) - free_before, freed)
    note = f"Old versions could not be removed: {'; '.join(problems)}" if problems else ""
    trashed, failed = _trash_user_data(user_data, user, channel, history)
    history.finish("done", note, total)  # a failed Cleanup Step does not undo the Removal
    return _finish(channel, Exit.OK, "done", f"Removed. {note}".strip(), removed=[name],
                   marked_explicit=[], space_freed=total, steps=[r.to_dict() for r in steps], trashed=trashed,
                   user_data_failed=failed, trash_note=TRASH_NOTE if trashed else "")


def _remove_old_revisions(plan: Plan, channel: Channel, history: HistoryWriter,
                          snapd: SnapdClient, root: Path) -> list[str]:
    """The Cleanup Step after a Removal. Returns what failed, each with its reason."""
    if not plan.old_revisions:
        return []
    result = old_revisions_step(plan.old_revisions, snapd, root)
    history.step(STEP_OLD_REVISIONS, result.outcome, result.space_freed)
    channel.emit("step", name=STEP_OLD_REVISIONS, outcome=result.outcome, space_freed=result.space_freed,
                 reason=result.reason)
    return result.reason.split("; ") if result.reason else []


def old_revisions_step(old_revisions: tuple[tuple[str, str], ...], snapd: SnapdClient, root: Path) -> StepResult:
    """The "old versions of other snaps" Cleanup Step: one POST per revision, then trust snapd's
    list, not its answers. Also the standalone "Clean up system" step."""
    free_before = _free(root)
    problems = {}
    for snap, revision in old_revisions:
        try:
            snapd.wait(snapd.remove(snap, revision=revision))
        except (SnapdError, OSError, ValueError) as error:
            problems[(snap, revision)] = str(error)
    try:
        left = {(s["name"], s["revision"]) for s in snapd.get("/v2/snaps?select=all")}
    except _UNREADABLE:
        left = set(old_revisions)
    for pair in old_revisions:
        if pair in left:
            problems.setdefault(pair, "it is still installed")
    reasons = [f"{snap} {revision}: {why}" for (snap, revision), why in problems.items()]
    return StepResult(
        SNAP_STEPS[0], "failed" if reasons else "done", max(_free(root) - free_before, 0),
        "; ".join(reasons), tuple(f"{snap} {revision}" for snap, revision in old_revisions if (snap, revision) not in problems))


def _failed(channel: Channel, history: HistoryWriter, backend: SnapBackend, name: str,
            reason: str, started: bool, code: Exit = Exit.FAILED) -> Exit:
    from karmel.helper.main import _finish, _step

    status = "interrupted" if code is Exit.INTERRUPTED else "failed"
    if started:
        _step(channel, history, "remove", "failed")
    state = _state(backend, name)
    history.finish(status, f"{reason} {state}")
    return _finish(channel, code, status, reason, state=state)


def _installed(backend: SnapBackend, name: str) -> bool | None:
    """Whether snapd lists the snap; None when snapd cannot be read."""
    try:
        return any(i.name == name for i in backend.list_items())
    except _UNREADABLE:
        return None


def _state(backend: SnapBackend, name: str) -> str:
    """Where the snap stands, in plain words, for a result that is not a success."""
    present = _installed(backend, name)
    if present is None:
        return f"The state of {name} could not be read."
    return f"{name} is still installed." if present else f"{name} was removed."


def _free(root: Path) -> int:
    return shutil.disk_usage(root).free
