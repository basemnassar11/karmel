"""A Flatpak Removal inside the helper (ADR 0001): look again, check, uninstall through
libflatpak, verify, then the ticked "unused runtimes" Cleanup Step.

The system installation is changed here, as root. A per-user installation is only ever
touched by a child that has dropped to the invoking user (privdrop.run_as_user), never as
root: the root helper does not even load it. Both do the same work, `_do`, once to check
(nothing changes) and once to remove, so the Preview's checks run again in the process
that makes the change: still installed, no app uses it, nothing Protected, same fingerprint.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from pathlib import Path

from karmel.backends.flatpak import FlatpakBackend, PreviewChanged, load_installations
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.helper.ops import CHANGED, Run, TRASH_NOTE, UserSide, cancelled, changed, end, finish, machine_facts, run_left_behind, step, trash_user_data
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import FLATPAK_STEPS, LEFT_BEHIND_STEP, Exit, Plan, PlanRejected, StepResult
from karmel.helper.space import free_space
from karmel.helper.user_files import UnsafePath, check_leftover_path

TEST_FLATPAK_VAR = "KARMEL_HELPER_TEST_FLATPAK"  # test mode only: a fake libflatpak's state file
# Test mode only: the module (it lives in the tests tree, which only the test harness puts on sys.path)
# whose `state_providers(state_file)` stands in for libflatpak. Test mode never runs as root (main.py).
TEST_FLATPAK_MODULE_VAR = "KARMEL_HELPER_TEST_FLATPAK_MODULE"
UNUSED_STEP = FLATPAK_STEPS[0]  # "unused_runtimes"
SYSTEM_INSTALLATION = Path("/var/lib/flatpak")


def remove_flatpak(run: Run) -> Exit:
    plan, channel, history, user, test_root, environ = (
        run.plan, run.channel, run.history, run.user, run.test_root, run.environ)
    ref = plan.items[0]
    app_id = ref.split("/")[1]
    channel.emit("phase", phase="preparing", cancellable=True)
    try:  # text only: the helper reads nothing in the user's home as root
        user_data = [check_leftover_path(text, user.home, {app_id}) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    installations, transactions = _libflatpak(plan.per_user, test_root, environ)
    machine = machine_facts(run)
    measured = user.home if plan.per_user else (test_root or SYSTEM_INSTALLATION)

    def attempt(remove: bool) -> dict:
        def work() -> dict:  # runs as root for a system installation, as the user for a user one
            return _do(plan, installations, transactions, machine, remove, measured)

        if not plan.per_user:
            return work()
        return run_as_user(user.uid, user.home, work, _child_env(user))

    try:
        verdict = attempt(remove=False)
    except Exception as error:  # the child could not drop, crashed or died: nothing was changed
        return finish(channel, Exit.FAILED, "failed",
                       f"Karmel could not check this safely: {error}. Nothing was changed.")
    if verdict["status"] == "refused":
        raise PlanRejected(verdict["message"], verdict.get("code", ""), **verdict.get("params", {}))
    if verdict["status"] == "changed":
        return changed(channel, history)
    history.details.update(verdict["details"])  # what a Reinstall needs to put it back from the same remote
    if channel.cancel_requested():
        return cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()
    try:
        done = attempt(remove=True)
    except Exception as error:  # it may have changed things before it died
        reason = f"The removal did not finish: {error}"
        step(channel, history, "remove", "failed")
        history.finish("interrupted", reason)
        return finish(channel, Exit.INTERRUPTED, "interrupted", reason)
    if done["status"] in ("refused", "changed"):  # the system moved between the check and the change
        return changed(channel, history)

    channel.emit("phase", phase="verifying", cancellable=False)
    if done["status"] == "failed":
        reason = f"The removal did not finish: {done['message']}"
        step(channel, history, "remove", "failed")
        history.finish("failed", f"{reason} {done['state']}")
        return finish(channel, Exit.FAILED, "failed", reason, state=done["state"])
    step(channel, history, "remove", "done", done["space_freed"])
    steps = [StepResult.from_dict(d) for d in done["steps"]]
    for result in steps:  # the Removal is done whatever its Cleanup Steps did
        step(channel, history, result.name, result.outcome, result.space_freed, result.reason, result.cleaned)
    stopped = channel.cancel_requested()  # honoured between steps: the Removal is done, the rest is skipped
    if LEFT_BEHIND_STEP in plan.steps and not stopped:
        steps.append(run_left_behind(run))
    trashed, failed = ([], []) if stopped or (stopped := channel.cancel_requested()) else trash_user_data(user_data, run)
    total = max(done["space_freed"] + sum(r.space_freed for r in steps), 0)
    return end(run, "Removed.", stopped=stopped, space_freed=total, removed=[app_id], marked_explicit=[],
               steps=[r.to_dict() for r in steps], trashed=trashed,
               user_data_failed=failed, trash_note=TRASH_NOTE if trashed else "")


def _do(plan: Plan, installations, transactions, machine, remove: bool, measured: Path) -> dict:
    """Check (and with `remove`, then uninstall) the plan's ref in the one installation it names.
    Returns a JSON-able verdict: status ok/refused/changed (and done/failed after removing)."""
    backend = FlatpakBackend(installations, transactions, read_catalogs=False)
    ref = plan.items[0]
    try:
        item = backend.item_for(ref, plan.per_user)
    except LookupError:
        return {"status": "refused", "message": f"{ref} is not installed."}
    sim = backend.simulate(item, plan.mode)
    if sim.used_by:  # also libflatpak's own guard, but name the apps before anything is tried
        return {"status": "refused", "message": f"{item.name} is still used by {', '.join(sim.used_by)}."}
    if protected.check((item,), machine):
        return {"status": "refused", "message": f"This would remove something the computer needs: {item.name}.",
                "code": "protected", "params": {"names": item.name}}
    if fingerprint(item, plan.mode, sim) != plan.fingerprint:
        return {"status": "changed", "message": CHANGED}
    if not remove:
        details = {
            "version": item.version, "build": item.flatpak.commit, "origin": item.flatpak.origin,
            "per_user": item.flatpak.per_user,
        }
        if item.display_name:
            details["name"] = item.display_name
        return {"status": "ok", "details": details}

    free_before = free_space([measured])
    message = ""
    try:
        backend.execute(item)
    except PreviewChanged:  # libflatpak planned more than the Preview showed; it removed nothing
        return {"status": "changed", "message": CHANGED}
    except Exception as error:  # FlatpakFailed, or a GLib.Error from outside the transaction
        message = str(error)
    if backend.still_installed([ref], plan.per_user):  # success only once libflatpak no longer lists it
        message = message or "The removal finished but the Flatpak is still installed."
        return {"status": "failed", "message": message, "state": f"{item.name} is still installed."}
    freed = max(free_space([measured]) - free_before, 0)
    steps = ([_unused_runtimes(backend, plan.per_user, sim.unused_refs, machine, measured).to_dict()]
             if UNUSED_STEP in plan.steps else [])
    return {"status": "done", "space_freed": freed, "steps": steps}


def _unused_runtimes(backend: FlatpakBackend, per_user: bool, previewed, machine, measured: Path) -> StepResult:
    """The Cleanup Step: uninstall the runtimes and extensions the Preview showed, and only those
    that are still unused now that the item is gone, in the installation of that kind (the
    standalone "Clean up system" runs it once in each)."""
    try:
        unused = backend.unused_now(per_user)
        items = [i for i in previewed if i.flatpak.ref in unused]
        if hits := protected.check(items, machine):
            names = ", ".join(h.item.name for h in hits)
            return StepResult(UNUSED_STEP, "skipped", reason=f"It would remove something the computer needs: {names}.",
                              code="protected", params={"names": names})
        if not items:
            return StepResult(UNUSED_STEP, "done")
        refs = [i.flatpak.ref for i in items]
        free_before = free_space([measured])
        backend.uninstall(refs, per_user)
        if left := backend.still_installed(refs, per_user):
            names = ", ".join(sorted(left))
            return StepResult(UNUSED_STEP, "failed", reason=f"Still there afterwards: {names}.",
                              code="still_there", params={"names": names})
        return StepResult(UNUSED_STEP, "done", free_space([measured]) - free_before, cleaned=tuple(i.name for i in items))
    except Exception as error:  # any failure is this step's, reported with its reason
        return StepResult(UNUSED_STEP, "failed", reason=str(error))


def _libflatpak(per_user: bool, test_root: Path | None, environ: Mapping[str, str]):
    """(installations, transactions) for one installation kind, so the
    root helper never looks at a user installation and the user's child never at the system one.
    Both are called where the work runs, after the child has set its environment."""
    transactions = None

    def provide():
        return load_installations(system=not per_user, user=per_user)

    if test_root and TEST_FLATPAK_VAR in environ:  # test mode never runs as root
        fake = importlib.import_module(environ[TEST_FLATPAK_MODULE_VAR])
        provide, transactions = fake.state_providers(environ[TEST_FLATPAK_VAR])
    return (lambda: [i for i in provide() if i.get_is_user() == per_user]), transactions


def _child_env(user: UserSide) -> dict[str, str]:
    """The whole environment of the per-user child: libflatpak finds the user installation
    from FLATPAK_USER_DIR, never from root's or the caller's variables."""
    return {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
            "XDG_DATA_HOME": str(user.home / ".local/share"), "XDG_CACHE_HOME": str(user.home / ".cache"),
            "XDG_CONFIG_HOME": str(user.home / ".config"),
            "FLATPAK_USER_DIR": str(user.home / ".local/share/flatpak"), "LC_ALL": "C.UTF-8"}
