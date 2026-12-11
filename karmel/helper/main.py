"""The one-shot privileged helper (ADR 0001): validate, simulate again, change, verify.

Started by pkexec once per confirmed Operation, as root. It trusts nothing it is
given: the argument, the environment and stdin are all checked before anything
changes. It exits with a code from protocol.Exit (never pkexec's 126/127) after one
final "result" JSON line.
"""

from __future__ import annotations

import os
import pwd
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.backends.base import SimulationCancelled
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.core.model import RemovalMode
from karmel.helper.apt_system import AptSystem, FixtureSystem, LockBusy, NotStarted
from karmel.helper.batch_remove import remove_batch
from karmel.helper.channel import Channel
from karmel.helper.cleanup import previewed_sets, run_steps
from karmel.helper.file_items import TEST_TOOLS_VAR, remove_files
from karmel.helper.flatpak_remove import remove_flatpak
from karmel.helper.left_behind_cleanup import TEST_SYSTEMCTL_VAR, Commands
from karmel.helper.ops import HISTORY_NOTE, Run, TRASH_NOTE, UserSide, cancelled, changed, end, finish, machine_facts, run_left_behind, step, trash_user_data
from karmel.helper.protocol import ACTIONS, LEFT_BEHIND_STEP, Exit, PlanRejected, parse_plan
from karmel.helper.reinstall import reinstall
from karmel.helper.repair import repair
from karmel.helper.snap_removal import remove_snap
from karmel.helper.space import APT_DIRS, free_space, under
from karmel.helper.system_cleanup import system_cleanup
from karmel.helper.user_files import UnsafePath, check_leftover_path
from karmel.history import HistoryUser, HistoryWriter, history_path

TEST_ROOT_VAR = "KARMEL_HELPER_TEST_ROOT"
TEST_CANCEL_WAIT_VAR = "KARMEL_HELPER_TEST_CANCEL_WAIT"  # test mode only: seconds each cancel poll waits
TEST_HOME_VAR = "KARMEL_HELPER_TEST_HOME"  # test mode only: a fake home folder
_UID_RE = re.compile(r"[0-9]{1,9}")


@dataclass(frozen=True)
class RunMode:
    """How this run was started. `error` set means refuse to run."""

    uid: int | None = None  # the invoking user, from pkexec
    test_root: Path | None = None  # a fixture APT root; only ever set when not root
    error: str = ""


def resolve_run_mode(euid: int, environ: Mapping[str, str], real_uid: int | None = None) -> RunMode:
    """Production is root started by pkexec. Test mode is for unprivileged runs only:
    as root the test variable is an error, so it can never redirect a privileged run.
    (pkexec also drops every variable but a few safe ones before starting us.)"""
    test_root = environ.get(TEST_ROOT_VAR)
    if euid == 0 and test_root is not None:
        return RunMode(error="Test mode is not allowed as root: the helper must be started by pkexec.")
    if euid != 0 and test_root is None:
        return RunMode(error="The helper must be started by pkexec, as root.")
    raw = environ.get("PKEXEC_UID")
    if raw is None and test_root is not None:
        uid = os.getuid() if real_uid is None else real_uid
    elif raw is not None and _UID_RE.fullmatch(raw):
        uid = int(raw)
    else:
        return RunMode(error="The helper must be started by pkexec, which names the invoking user.")
    try:
        if uid == 0:
            raise KeyError
        pwd.getpwuid(uid)
    except KeyError:
        return RunMode(error="The invoking user is not a normal user account.")
    return RunMode(uid=uid, test_root=Path(test_root) if test_root else None)


def main(argv: list[str], environ: Mapping[str, str] = os.environ) -> int:
    # Test mode only (it is refused as root): the tests time a cancel request by making each poll wait for one.
    channel = Channel(wait=float(environ.get(TEST_CANCEL_WAIT_VAR, 0)) if TEST_ROOT_VAR in environ else 0)
    try:
        code = _run(argv, environ, channel)
    except PlanRejected as rejected:
        code = finish(channel, Exit.REFUSED, "refused", str(rejected),
                      reason_code=rejected.code, reason_params=rejected.params)
    except Exception as error:  # a bug must still end with a result line and a safe code
        code = finish(channel, Exit.FAILED, "failed", f"The helper failed unexpectedly: {error}")
    return int(code)


def _run(argv: list[str], environ: Mapping[str, str], channel: Channel) -> Exit:
    mode = resolve_run_mode(os.geteuid(), environ)
    if mode.error:
        return finish(channel, Exit.REFUSED, "refused", mode.error)
    if len(argv) != 2 or argv[1] not in ACTIONS:
        return finish(channel, Exit.REFUSED, "refused",
                       f"The helper takes exactly one action: {', '.join(ACTIONS)}.")
    plan = parse_plan(channel.read_plan_line(), argv[1])

    system = FixtureSystem(mode.test_root, environ.get("KARMEL_HELPER_TEST_DPKG", "")) if mode.test_root else AptSystem("/")
    if not mode.test_root:
        # ponytail: pkexec already sets a clean environment; these only quiet the tools.
        os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", DEBIAN_FRONTEND="noninteractive",
                          APT_LISTCHANGES_FRONTEND="none", LC_ALL="C.UTF-8")
    history = HistoryWriter(history_path(mode.test_root), plan.action,
                            HistoryUser(mode.uid, pwd.getpwuid(mode.uid).pw_name), plan.items, plan.source,
                            on_failure=lambda: channel.notes.append(HISTORY_NOTE))
    user = pwd.getpwuid(mode.uid)
    home = Path(environ[TEST_HOME_VAR]) if mode.test_root and TEST_HOME_VAR in environ else Path(user.pw_dir)
    side = UserSide(mode.uid, user.pw_name, home, Commands(mode.test_root, environ.get(TEST_SYSTEMCTL_VAR, "")))
    run = Run(plan, channel, history, side, mode.test_root, environ, system)
    try:
        return _dispatch(run, mode)
    except PlanRejected as rejected:  # nothing changed, but it is in the History all the same
        history.finish("refused", str(rejected))
        raise


def _dispatch(run: Run, mode: RunMode) -> Exit:
    plan, environ = run.plan, run.environ
    if plan.action == "repair":
        return repair(run)
    if plan.action == "cleanup":
        return system_cleanup(run)
    if plan.action == "reinstall":
        return reinstall(run)
    if plan.source == "multi":
        tools = Path(environ[TEST_TOOLS_VAR]) if mode.test_root and TEST_TOOLS_VAR in environ else Path("/usr/bin")
        return remove_batch(run, tools)
    if plan.source == "snap":
        return remove_snap(run)
    if plan.source == "flatpak":
        return remove_flatpak(run)
    if plan.source != "apt":  # an AppImage or Manual Install: files, not packages
        tools = Path(environ[TEST_TOOLS_VAR]) if mode.test_root and TEST_TOOLS_VAR in environ else Path("/usr/bin")
        return remove_files(run, tools)
    return _remove(run)


def _remove(run: Run) -> Exit:
    plan, system, channel, history, user = run.plan, run.system, run.channel, run.history, run.user
    backend = AptBackend(system.root)
    name = plan.items[0]
    channel.emit("phase", phase="preparing", cancellable=True)

    # The helper's own fresh read of the system: every name must be installed.
    installed = backend.installed_items((name, *plan.mark_explicit))
    for wanted in (name, *plan.mark_explicit):
        if wanted not in installed:
            raise PlanRejected(f"{wanted} is not installed.")
    item = installed[name]
    history.details.update(version=item.version, build=item.version)  # what a Reinstall compares with
    names = {item.name, *item.launcher_ids, *item.wm_classes}
    try:  # text only: the helper reads nothing in the user's home as root
        user_data = [check_leftover_path(text, user.home, names) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    if channel.cancel_requested():
        return cancelled(channel, history)

    # The lock first: another program mid-install looks like an interrupted dpkg.
    try:
        system.probe_lock()
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, reason_code="lock_busy")
    if problem := describe_problem(system.root):
        reason = "The package system is not in a state to change safely. Nothing was changed."
        history.finish("failed", f"{reason} {problem}")  # the state is part of the record
        return finish(channel, Exit.REFUSED, "broken", reason, state=problem)

    try:
        sim = backend.simulate(
            installed[name], plan.mode, frozenset(plan.mark_explicit),
            lambda done, total: channel.emit("progress", done=done, total=total),
            channel.cancel_requested)
    except SimulationCancelled:
        return cancelled(channel, history)

    removing = (installed[name], *sim.orphaned_dependencies, *sim.dependent_items)
    history.orphaned = sorted(i.name for i in sim.orphaned_dependencies)
    if hits := protected.check(removing, machine_facts(run)):
        names = ", ".join(h.item.name for h in hits)
        raise PlanRejected(f"This would remove something the computer needs: {names}.", "protected", names=names)
    kept = sorted(i.name for i in sim.kept_dependencies)
    if kept != sorted(plan.mark_explicit) or \
            fingerprint(installed[name], plan.mode, sim) != plan.fingerprint:
        return changed(channel, history)
    if channel.cancel_requested():
        return cancelled(channel, history)
    # From here the system changes; cancel is refused until the step finishes.
    channel.emit("phase", phase="changing", cancellable=False)
    expected = {i.name for i in removing}
    free_before = free_space(under(system.root, APT_DIRS), system.root)
    previewed = previewed_sets(sim)
    started = False
    history.begin()  # from here on, a record on disk says the system may be changing
    try:
        if kept:
            system.mark_manual(kept)
            step(channel, history, "keep")
        started = True
        system.remove(name, plan.mode is RemovalMode.REMOVE_COMPLETELY, expected,
                      lambda done, total: channel.emit("progress", done=done, total=total))
    except LockBusy:
        reason = "Another program is installing or removing software."
        state = _state(system.root, backend, expected)
        history.finish("failed", f"{reason} {state}")
        return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state, reason_code="lock_busy")
    except Exception as error:
        code, status = (Exit.INTERRUPTED, "interrupted") if started and not isinstance(
            error, NotStarted) else (Exit.FAILED, "failed")
        reason = f"The removal did not finish: {error}"
        if started:
            step(channel, history, "remove", "failed")
        state = _state(system.root, backend, expected)
        history.finish(status, f"{reason} {state}")  # "failed" or "interrupted"
        return finish(channel, code, status, reason, state=state)

    # Success only once the packages are really gone.
    channel.emit("phase", phase="verifying", cancellable=False)
    remaining = sorted(set(backend.installed_items(expected)))
    freed = max(free_space(under(system.root, APT_DIRS), system.root) - free_before, 0)
    if remaining:
        reason = "The removal finished but some packages are still installed."
        state = _state(system.root, backend, expected)
        step(channel, history, "remove", "failed", freed)
        history.finish("failed", f"{reason} {state}", freed)
        return finish(channel, Exit.FAILED, "failed", reason, state=state)
    step(channel, history, "remove", "done", freed)
    # The ticked Cleanup Steps, then the ticked Leftover User Data: the Removal is done whatever they do.
    # A cancel is honoured between steps: the Removal is done, the steps after the stop do not run.
    steps, stopped = [], channel.cancel_requested()
    if plan.steps and not stopped:
        channel.emit("phase", phase="cleaning", cancellable=False)
        steps, stopped = run_steps(
            plan.steps, system, backend, machine_facts(run), previewed,
            lambda r: step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned),
            lambda done, total: channel.emit("progress", done=done, total=total), channel.cancel_requested)
    if LEFT_BEHIND_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        steps.append(run_left_behind(run))
    trashed, failed = ([], []) if stopped or (stopped := channel.cancel_requested()) else trash_user_data(user_data, run)
    total = max(freed + sum(r.space_freed for r in steps), 0)
    return end(run, "Removed.", stopped=stopped, space_freed=total, removed=sorted(expected),
               marked_explicit=kept, steps=[r.to_dict() for r in steps],
               trashed=trashed, user_data_failed=failed, trash_note=TRASH_NOTE if trashed else "")


def _state(root, backend: AptBackend, expected: set[str]) -> str:
    """Where the system stands, in plain words, for a result that is not a success."""
    try:
        left = sorted(backend.installed_items(expected))
        problem = describe_problem(root)
    except Exception:
        return "The state of the packages could not be read; run Repair."
    if len(left) == len(expected):
        what = "Nothing was removed."
    elif left:
        what = f"Partly removed. Still installed: {', '.join(left)}."
    else:
        what = "Everything was removed."
    return f"{what} {problem}".strip()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
