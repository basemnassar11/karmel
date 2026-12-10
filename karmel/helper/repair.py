"""The Repair Operation inside the helper: finish interrupted changes, fix broken dependencies.

Same discipline as a Removal (main._remove): look again, check Protected Items, compare
the Preview's fingerprint, record each step in the History, then verify the result.
"""

from __future__ import annotations

from karmel.backends.apt_health import describe_problem
from karmel.backends.apt_repair import simulate_repair
from karmel.core import protected
from karmel.core.repair import repair_fingerprint
from karmel.helper.apt_system import AptSystem, LockBusy
from karmel.helper.channel import Channel
from karmel.helper.main import _cancelled, _finish, _machine, _step
from karmel.helper.protocol import Exit, Plan, PlanRejected
from karmel.history import HistoryWriter


def repair(plan: Plan, system: AptSystem, channel: Channel, history: HistoryWriter) -> Exit:
    channel.emit("phase", phase="preparing", cancellable=True)
    try:
        system.probe_lock()  # first: another program mid-install looks like an interrupted dpkg
    except LockBusy:
        reason = "Another program is installing or removing software. Nothing was changed."
        history.finish("failed", reason)
        return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)

    sim = simulate_repair(system.root)  # the helper's own fresh look
    if hits := protected.check(sim.removals, _machine(system)):
        names = ", ".join(h.item.name for h in hits)
        raise PlanRejected(f"This would remove something the computer needs: {names}.")
    if sim.unresolved:
        raise PlanRejected(f"The dependencies cannot be fixed automatically: {sim.unresolved}")
    if repair_fingerprint(sim) != plan.fingerprint:
        return _finish(channel, Exit.NOTHING_CHANGED, "changed",
                       "The system changed since the Preview. Nothing was changed.")
    if channel.cancel_requested():
        return _cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)
    installs = {name for name, _ in sim.installs}
    removals = {i.name for i in sim.removals}
    history.begin()
    failures: list[str] = []
    for name, action in (
        ("configure", system.configure_pending),
        ("fix-broken", lambda: system.fix_broken(
            installs, removals, lambda done, total: channel.emit("progress", done=done, total=total))),
    ):
        try:
            action()
        except LockBusy:
            reason = "Another program is installing or removing software."
            state = _state(system)
            history.finish("failed", f"{reason} {state}")
            return _finish(channel, Exit.LOCK_BUSY, "lock_busy", reason, state=state)
        except Exception as error:  # the next step may still fix it; the final check decides
            failures.append(str(error))
            _step(channel, history, name, "failed")
        else:
            _step(channel, history, name, "done")

    channel.emit("phase", phase="verifying", cancellable=False)
    state = _state(system)
    if describe_problem(system.root):  # dpkg's complaint alone is not failure: fix-broken may have cured it
        reason = "The repair did not finish: " + (" ".join(failures) or "problems remain.")
        history.finish("failed", f"{reason} {state}")
        return _finish(channel, Exit.FAILED, "failed", reason, state=state)
    history.finish("done")
    return _finish(channel, Exit.OK, "done", "Repaired.", removed=sorted(removals))


def _state(system: AptSystem) -> str:
    try:
        return describe_problem(system.root) or "The package system is in good order."
    except Exception:
        return "The state of the packages could not be read; run Repair."
