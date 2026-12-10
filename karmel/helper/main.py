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
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_health import describe_problem
from karmel.backends.base import SimulationCancelled
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.core.model import RemovalMode
from karmel.core.protected import MachineFacts
from karmel.helper.apt_system import AptSystem, FixtureSystem, LockBusy, NotStarted
from karmel.helper.channel import Channel
from karmel.helper.cleanup import leftover_config_names, run_steps
from karmel.helper.left_behind_cleanup import (
    TEST_SYSTEMCTL_VAR, Commands, Footprint, apt_footprint, clean_left_behind)
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import ACTIONS, LEFT_BEHIND_STEP, Exit, Plan, PlanRejected, StepResult, parse_plan
from karmel.helper.snap_removal import remove_snap
from karmel.helper.user_files import UnsafePath, check_leftover_path, trash_paths
from karmel.history import HistoryUser, HistoryWriter, history_path
from karmel.machine_facts import read_machine_facts

TEST_ROOT_VAR = "KARMEL_HELPER_TEST_ROOT"
TEST_HOME_VAR = "KARMEL_HELPER_TEST_HOME"  # test mode only: a fake home folder
TRASH_NOTE = "moved to Trash; empty Trash to free it"
_UID_RE = re.compile(r"[0-9]{1,9}")


@dataclass(frozen=True)
class UserSide:
    """The invoking user, for per-user work (never root, never the environment's HOME)."""

    uid: int
    name: str
    home: Path
    commands: Commands = field(default_factory=Commands)  # the tools the Cleanup Steps run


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
    channel = Channel()
    try:
        code = _run(argv, environ, channel)
    except PlanRejected as rejected:
        code = _finish(channel, Exit.REFUSED, "refused", str(rejected))
    except Exception as error:  # a bug must still end with a result line and a safe code
        code = _finish(channel, Exit.FAILED, "failed", f"The helper failed unexpectedly: {error}")
    return int(code)


def _finish(channel: Channel, code: Exit, status: str, message: str, **fields) -> Exit:
    channel.emit("result", status=status, message=message, **fields)
    return code


def _run(argv: list[str], environ: Mapping[str, str], channel: Channel) -> Exit:
    mode = resolve_run_mode(os.geteuid(), environ)
    if mode.error:
        return _finish(channel, Exit.REFUSED, "refused", mode.error)
    if len(argv) != 2 or argv[1] not in ACTIONS:
        return _finish(channel, Exit.REFUSED, "refused",
                       f"The helper takes exactly one action: {', '.join(ACTIONS)}.")
    plan = parse_plan(channel.read_plan_line(), argv[1])

    system = FixtureSystem(mode.test_root, environ.get("KARMEL_HELPER_TEST_DPKG", "")) if mode.test_root else AptSystem("/")
    if not mode.test_root:
        # ponytail: pkexec already sets a clean environment; these only quiet the tools.
        os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", DEBIAN_FRONTEND="noninteractive",
                          APT_LISTCHANGES_FRONTEND="none", LC_ALL="C.UTF-8")
    history = HistoryWriter(history_path(mode.test_root), plan.action,
                            HistoryUser(mode.uid, pwd.getpwuid(mode.uid).pw_name), plan.items, plan.source)
    if plan.action == "repair":
        from karmel.helper.repair import repair  # here, not at the top: it uses this module's helpers
        return repair(plan, system, channel, history)
    user = pwd.getpwuid(mode.uid)
    home = Path(environ[TEST_HOME_VAR]) if mode.test_root and TEST_HOME_VAR in environ else Path(user.pw_dir)
    side = UserSide(mode.uid, user.pw_name, home, Commands(mode.test_root, environ.get(TEST_SYSTEMCTL_VAR, "")))
    if plan.action == "cleanup":
        from karmel.helper.system_cleanup import system_cleanup  # here, not at the top: it uses this module's helpers
        return system_cleanup(plan, system, channel, history, side, mode.test_root, environ)
    if plan.action == "reinstall":
        from karmel.helper.reinstall import reinstall  # here, not at the top: it uses this module's helpers
        return reinstall(plan, system, channel, history, side, mode.test_root, environ)
    if plan.source == "snap":
        return remove_snap(plan, channel, history, mode.test_root, environ, side)
    if plan.source == "flatpak":
        from karmel.helper.flatpak_remove import remove_flatpak  # here, not at the top: it uses this module's helpers
        return remove_flatpak(plan, channel, history, side, mode.test_root, environ)
    if plan.source != "apt":  # an AppImage or Manual Install: files, not packages
        from karmel.helper.file_items import TEST_TOOLS_VAR, remove_files
        tools = Path(environ[TEST_TOOLS_VAR]) if mode.test_root and TEST_TOOLS_VAR in environ else Path("/usr/bin")
        return remove_files(plan, channel, history, side, mode.test_root or Path("/"), tools)
    return _remove(plan, system, channel, history, side)


def _remove(plan: Plan, system: AptSystem, channel: Channel, history: HistoryWriter,
            user: UserSide) -> Exit:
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
        return _cancelled(channel, history)

    # The lock first: another program mid-install looks like an interrupted dpkg.
    try:
        system.probe_lock()
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)
    if problem := describe_problem(system.root):
        reason = "The package system is not in a state to change safely. Nothing was changed."
        history.finish("failed", f"{reason} {problem}")  # the state is part of the record
        return _finish(channel, Exit.REFUSED, "broken", reason, state=problem)

    try:
        sim = backend.simulate(
            installed[name], plan.mode, frozenset(plan.mark_explicit),
            lambda done, total: channel.emit("progress", done=done, total=total),
            channel.cancel_requested)
    except SimulationCancelled:
        return _cancelled(channel, history)

    removing = (installed[name], *sim.orphaned_dependencies, *sim.dependent_items)
    history.orphaned = sorted(i.name for i in sim.orphaned_dependencies)
    if hits := protected.check(removing, _machine(system)):
        names = ", ".join(h.item.name for h in hits)
        raise PlanRejected(f"This would remove something the computer needs: {names}.")
    kept = sorted(i.name for i in sim.kept_dependencies)
    if kept != sorted(plan.mark_explicit) or \
            fingerprint(installed[name], plan.mode, sim) != plan.fingerprint:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed",
                       "The system changed since the Preview. Nothing was changed.")
    if channel.cancel_requested():
        return _cancelled(channel, history)
    # From here the system changes; cancel is refused until the step finishes.
    channel.emit("phase", phase="changing", cancellable=False)
    expected = {i.name for i in removing}
    free_before = shutil.disk_usage(system.root).free
    rc_before = leftover_config_names(backend) if "leftover_config" in plan.steps else frozenset()
    footprint = apt_footprint(system.root, name, item.launcher_ids)  # dpkg rewrites the list on removal
    started = False
    history.begin()  # from here on, a record on disk says the system may be changing
    try:
        if kept:
            system.mark_manual(kept)
            _step(channel, history, "keep")
        started = True
        system.remove(name, plan.mode is RemovalMode.REMOVE_COMPLETELY, expected,
                      lambda done, total: channel.emit("progress", done=done, total=total))
    except LockBusy:
        reason = "Another program is installing or removing software."
        state = _state(system.root, backend, expected)
        history.finish("failed", f"{reason} {state}")
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state)
    except Exception as error:
        code, status = (Exit.INTERRUPTED, "interrupted") if started and not isinstance(
            error, NotStarted) else (Exit.FAILED, "failed")
        reason = f"The removal did not finish: {error}"
        if started:
            _step(channel, history, "remove", "failed")
        state = _state(system.root, backend, expected)
        history.finish(status, f"{reason} {state}")  # "failed" or "interrupted"
        return _finish(channel, code, status, reason, state=state)

    # Success only once the packages are really gone.
    channel.emit("phase", phase="verifying", cancellable=False)
    remaining = sorted(set(backend.installed_items(expected)))
    freed = max(shutil.disk_usage(system.root).free - free_before, 0)
    if remaining:
        reason = "The removal finished but some packages are still installed."
        state = _state(system.root, backend, expected)
        _step(channel, history, "remove", "failed", freed)
        history.finish("failed", f"{reason} {state}", freed)
        return _finish(channel, Exit.FAILED, "failed", reason, state=state)
    _step(channel, history, "remove", "done", freed)
    # The ticked Cleanup Steps, then the ticked Leftover User Data: the Removal is done whatever they do.
    steps = []
    if plan.steps:
        channel.emit("phase", phase="cleaning", cancellable=False)
        steps = run_steps(
            plan.steps, system, backend, _machine(system), rc_before,
            lambda r: _step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned),
            lambda done, total: channel.emit("progress", done=done, total=total))
    if LEFT_BEHIND_STEP in plan.steps:
        steps.append(run_left_behind(plan, footprint, system.root, user, channel, history))
    trashed, failed = _trash_user_data(user_data, user, channel, history)
    total = max(freed + sum(r.space_freed for r in steps), 0)
    history.finish("done", space_freed=total)
    return _finish(channel, Exit.OK, "done", "Removed.", removed=sorted(expected),
                   marked_explicit=kept, space_freed=total, steps=[r.to_dict() for r in steps],
                   trashed=trashed, user_data_failed=failed, trash_note=TRASH_NOTE if trashed else "")


def run_left_behind(plan: Plan, footprint: Footprint, root: Path, user: UserSide, channel: Channel,
                    history: HistoryWriter) -> StepResult:
    """The Left-behind Entries step, after the Removal (any Source). Like every step, it never
    changes the Removal's outcome; what it did and did not do is in the step's record."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
           "XDG_RUNTIME_DIR": f"/run/user/{user.uid}", "LC_ALL": "C.UTF-8"}
    result = clean_left_behind(plan, footprint, root, user.home, user.uid, env, user.commands)
    _step(channel, history, result.name, result.outcome, result.space_freed, result.reason, result.cleaned)
    return result


def _trash_user_data(paths: list[Path], user: UserSide, channel: Channel,
                     history: HistoryWriter) -> tuple[list[str], list[dict]]:
    """Move the ticked Leftover User Data to the user's Trash, in a child that is the user.
    A failure is reported per folder; the Removal stays done and nothing is rolled back."""
    if not paths:
        return [], []
    env = {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
           "XDG_DATA_HOME": str(user.home / ".local/share"), "LC_ALL": "C.UTF-8"}
    try:
        outcomes = run_as_user(user.uid, user.home, lambda: trash_paths(paths, user.home), env)
    except Exception as error:  # the child could not drop, crashed or died: nothing was moved
        outcomes = {str(p): f"Karmel could not do this safely as you: {error}" for p in paths}
    trashed, failed = [], []
    for path, reason in outcomes.items():
        (failed.append({"path": path, "reason": reason}) if reason else trashed.append(path))
        _step(channel, history, "user_data", "failed" if reason else "done", home_folder=path)
    return trashed, failed


def _step(channel: Channel, history: HistoryWriter, name: str, outcome: str = "done",
          space_freed: int = 0, reason: str = "", cleaned=(), home_folder: str = "") -> None:
    """Record a finished step on disk, then tell the window."""
    history.step(name, outcome, space_freed, home_folder, reason=reason, cleaned=cleaned)
    channel.emit("step", name=name, outcome=outcome, space_freed=space_freed, reason=reason,
                 cleaned=list(cleaned), home_folder=home_folder)


def _cancelled(channel: Channel, history: HistoryWriter) -> Exit:
    history.finish("stopped")  # the user stopped it before any step (cancel is refused once changing)
    return _finish(channel, Exit.NOTHING_CHANGED, "cancelled", "Cancelled. Nothing was changed.")


def _machine(system: AptSystem) -> MachineFacts:
    return read_machine_facts(system.root, environ={})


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
