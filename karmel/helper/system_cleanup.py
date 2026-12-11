"""The standalone "Clean up system" Operation inside the helper (spec story 85): the Cleanup Steps of
every Source with no Removal, in one approved Operation.

Same discipline as a Removal: look again, compare the Preview's fingerprint, then run each ticked
step. The steps are the ones a Removal runs: cleanup.run_steps for APT, snap_removal's old
revisions, flatpak_remove's unused runtimes (once in the system installation, as root, and once in
the user installation, only in a child that dropped to the user) and the Left-behind Entries step.
Each is checked against the Protected Item rules and is its own History record; a step that fails
or is skipped never stops the others or undoes anything.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.protected import MachineFacts
from karmel.core.system_cleanup import cleanup_fingerprint, simulate_cleanup
from karmel.helper.apt_system import LockBusy
from karmel.helper.cleanup import previewed_sets, run_steps
from karmel.helper.flatpak_remove import SYSTEM_INSTALLATION, UNUSED_STEP, _child_env, _libflatpak, _unused_runtimes
from karmel.helper.ops import Run, UserSide, cancelled, changed, end, finish, machine_facts, run_left_behind, step
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import APT_STEPS, LEFT_BEHIND_STEP, SNAP_STEPS, Exit, StepResult
from karmel.helper.snap_removal import old_revisions_step, only_disabled, snap_socket
from karmel.helper.snapd_client import SnapdClient


def system_cleanup(run: Run) -> Exit:
    plan, system, channel, history, user = run.plan, run.system, run.channel, run.history, run.user
    test_root, environ, root = run.test_root, run.environ, run.root
    channel.emit("phase", phase="preparing", cancellable=True)
    if set(plan.steps) & set(APT_STEPS):
        try:
            system.probe_lock()  # first: another program mid-install looks like an interrupted dpkg
        except LockBusy:
            reason = "Another program is installing or removing software. Nothing was changed."
            history.finish("failed", reason)
            return finish(channel, Exit.LOCK_BUSY, "lock_busy", reason)

    # The helper's own fresh look at every Source; the user's Flatpak installation only in the child.
    apt = AptBackend(system.root)
    snap = SnapBackend(snap_socket(test_root, environ))
    system_flatpak = FlatpakBackend(*_libflatpak(False, test_root, environ), read_catalogs=False)
    sim = simulate_cleanup(apt, snap if snap.is_available() else None,
                           system_flatpak if system_flatpak.is_available() else None)
    machine = machine_facts(run)
    try:
        user_refs = _as_user(user, _user_flatpak(test_root, environ, machine))["refs"]
    except Exception as error:  # the child could not drop, crashed or died: nothing was changed
        return finish(channel, Exit.FAILED, "failed",
                       f"Karmel could not check this safely: {error}. Nothing was changed.")
    if cleanup_fingerprint(sim, user_refs) != plan.fingerprint or not only_disabled(plan.old_revisions, sim.old_revisions):
        return changed(channel, history)
    if channel.cancel_requested():
        return cancelled(channel, history)

    # From here the system changes; cancel is refused until each step finishes.
    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()
    results: list[StepResult] = []

    def record(result: StepResult) -> None:
        step(channel, history, result.name, result.outcome, result.space_freed, result.reason, result.cleaned)
        results.append(result)

    _, stopped = run_steps(plan.steps, system, apt, machine, previewed_sets(sim), record,
                           lambda done, total: channel.emit("progress", done=done, total=total), channel.cancel_requested)
    # A cancel is honoured between steps, never during one: what had finished stays done.
    if SNAP_STEPS[0] in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        snapd = SnapdClient(snap_socket(test_root, environ), 0.01 if test_root else 0.5)
        record(old_revisions_step(plan.old_revisions, snapd, root))
    if UNUSED_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        record(_unused_runtimes_everywhere(system_flatpak, sim.unused_refs, user_refs, user, test_root, environ, machine))
    if LEFT_BEHIND_STEP in plan.steps and not stopped and not (stopped := channel.cancel_requested()):
        results.append(run_left_behind(run))

    total = max(sum(r.space_freed for r in results), 0)
    return end(run, "Cleaned up.", stopped=stopped, space_freed=total, removed=[], marked_explicit=[],
               steps=[r.to_dict() for r in results])  # a failed or skipped step does not undo the others


def _unused_runtimes_everywhere(system_flatpak: FlatpakBackend, system_previewed, user_previewed: list[str],
                                user: UserSide, test_root: Path | None, environ: Mapping[str, str],
                                machine: MachineFacts) -> StepResult:
    """The one "unused runtimes" step, run in each installation on the refs the Preview showed (those
    still unused now) and reported as one result."""
    try:
        system = _unused_runtimes(system_flatpak, False, system_previewed, machine,
                                  test_root or SYSTEM_INSTALLATION)
    except Exception as error:  # reported as this step's failure, like every step
        system = StepResult(UNUSED_STEP, "failed", reason=str(error))
    try:
        mine = StepResult.from_dict(_as_user(user, _user_flatpak(test_root, environ, machine, (user_previewed, user.home)))["step"])
    except Exception as error:  # the child could not drop, crashed or died: nothing was changed in it
        mine = StepResult(UNUSED_STEP, "failed", reason=f"Karmel could not do this safely as you: {error}")
    parts = [r for r in (system, mine) if r]
    outcome = ("failed" if any(r.outcome == "failed" for r in parts)
               else "done" if any(r.outcome == "done" for r in parts) else "skipped")
    return StepResult(UNUSED_STEP, outcome, sum(r.space_freed for r in parts),
                      " ".join(r.reason for r in parts if r.reason), tuple(n for r in parts for n in r.cleaned))


def _user_flatpak(test_root: Path | None, environ: Mapping[str, str], machine: MachineFacts,
                  previewed: tuple[list[str], Path] | None = None):
    """The work for the child that is the user: list the unused refs of the user installation (changes
    nothing), or, given the refs the Preview showed and the folder to measure, uninstall those that
    are still unused."""
    # Read here, in the parent: the child clears the environment (which `environ` may be).
    installations, transactions = _libflatpak(True, test_root, environ)

    def work() -> dict:
        backend = FlatpakBackend(installations, transactions, read_catalogs=False)
        items = backend.unused_items()
        if previewed is None:
            return {"refs": sorted(i.flatpak.ref for i in items)}
        refs, measured = previewed
        return {"step": _unused_runtimes(backend, True, [i for i in items if i.flatpak.ref in refs],
                                         machine, measured).to_dict()}

    return work


def _as_user(user: UserSide, work) -> dict:
    return run_as_user(user.uid, user.home, work, _child_env(user))
