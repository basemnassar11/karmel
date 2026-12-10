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
from dataclasses import dataclass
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
from karmel.helper.protocol import ACTIONS, Exit, Plan, PlanRejected, parse_plan
from karmel.history import HistoryUser, HistoryWriter, history_path
from karmel.machine_facts import read_machine_facts

TEST_ROOT_VAR = "KARMEL_HELPER_TEST_ROOT"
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
                            HistoryUser(mode.uid, pwd.getpwuid(mode.uid).pw_name), plan.items)
    if plan.action == "repair":
        from karmel.helper.repair import repair  # here, not at the top: it uses this module's helpers
        return repair(plan, system, channel, history)
    return _remove(plan, system, channel, history)


def _remove(plan: Plan, system: AptSystem, channel: Channel, history: HistoryWriter) -> Exit:
    backend = AptBackend(system.root)
    name = plan.items[0]
    channel.emit("phase", phase="preparing", cancellable=True)

    # The helper's own fresh read of the system: every name must be installed.
    installed = backend.installed_items((name, *plan.mark_explicit))
    for wanted in (name, *plan.mark_explicit):
        if wanted not in installed:
            raise PlanRejected(f"{wanted} is not installed.")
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
    # The ticked Cleanup Steps: the Removal is done whatever they do.
    steps = []
    if plan.steps:
        channel.emit("phase", phase="cleaning", cancellable=False)
        steps = run_steps(
            plan.steps, system, backend, _machine(system), rc_before,
            lambda r: _step(channel, history, r.name, r.outcome, r.space_freed, r.reason, r.cleaned),
            lambda done, total: channel.emit("progress", done=done, total=total))
    total = max(freed + sum(r.space_freed for r in steps), 0)
    history.finish("done", space_freed=total)
    return _finish(channel, Exit.OK, "done", "Removed.", removed=sorted(expected),
                   marked_explicit=kept, space_freed=total, steps=[r.to_dict() for r in steps])


def _step(channel: Channel, history: HistoryWriter, name: str, outcome: str = "done",
          space_freed: int = 0, reason: str = "", cleaned=()) -> None:
    """Record a finished step on disk, then tell the window."""
    history.step(name, outcome, space_freed, reason=reason)
    channel.emit("step", name=name, outcome=outcome, space_freed=space_freed,
                 reason=reason, cleaned=list(cleaned))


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
