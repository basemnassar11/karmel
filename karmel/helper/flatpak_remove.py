"""A Flatpak Removal inside the helper (ADR 0001): look again, check, uninstall through
libflatpak, verify.

The system installation is changed here, as root. A per-user installation is only ever
touched by a child that has dropped to the invoking user (privdrop.run_as_user), never as
root: the root helper does not even load it. Both do the same work, `_do`, once to check
(nothing changes) and once to remove, so the Preview's checks run again in the process
that makes the change: still installed, no app uses it, nothing Protected, same fingerprint.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path

from karmel.backends.flatpak import (
    FlatpakBackend, FlatpakFailed, PreviewChanged, load_installations,
)
from karmel.core import protected
from karmel.core.fingerprint import fingerprint
from karmel.helper.channel import Channel
from karmel.helper.main import UserSide, _cancelled, _finish, _step, _trash_user_data
from karmel.helper.protocol import Exit, Plan, PlanRejected
from karmel.helper.user_files import UnsafePath, check_leftover_path
from karmel.history import HistoryWriter
from karmel.machine_facts import read_machine_facts

TEST_FLATPAK_VAR = "KARMEL_HELPER_TEST_FLATPAK"  # test mode only: a fake libflatpak's state file
CHANGED = "The system changed since the Preview. Nothing was changed."
SYSTEM_INSTALLATION = Path("/var/lib/flatpak")


def remove_flatpak(plan: Plan, channel: Channel, history: HistoryWriter, user: UserSide,
                   test_root: Path | None, environ: Mapping[str, str]) -> Exit:
    ref = plan.items[0]
    app_id = ref.split("/")[1]
    channel.emit("phase", phase="preparing", cancellable=True)
    try:  # text only: the helper reads nothing in the user's home as root
        user_data = [check_leftover_path(text, user.home, {app_id}) for text in plan.user_data]
    except UnsafePath as error:
        raise PlanRejected(str(error)) from None
    installations, transactions = _libflatpak(plan, test_root, environ)
    machine = read_machine_facts(test_root or "/", environ={})
    measured = user.home if plan.per_user else (test_root or SYSTEM_INSTALLATION)

    def attempt(remove: bool) -> dict:
        def work() -> dict:  # runs as root for a system installation, as the user for a user one
            return _do(plan, installations, transactions, machine, remove, measured)

        if not plan.per_user:
            return work()
        from karmel.helper.privdrop import run_as_user  # as _trash_user_data's: the one way to act as the user

        return run_as_user(user.uid, user.home, work, _child_env(user))

    try:
        verdict = attempt(remove=False)
    except Exception as error:  # the child could not drop, crashed or died: nothing was changed
        return _finish(channel, Exit.FAILED, "failed",
                       f"Karmel could not check this safely: {error}. Nothing was changed.")
    if verdict["status"] == "refused":
        raise PlanRejected(verdict["message"])
    if verdict["status"] == "changed":
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)
    if channel.cancel_requested():
        return _cancelled(channel, history)

    channel.emit("phase", phase="changing", cancellable=False)
    history.begin()
    try:
        done = attempt(remove=True)
    except Exception as error:  # it may have changed things before it died
        reason = f"The removal did not finish: {error}"
        _step(channel, history, "remove", "failed")
        history.finish("interrupted", reason)
        return _finish(channel, Exit.INTERRUPTED, "interrupted", reason)
    if done["status"] in ("refused", "changed"):  # the system moved between the check and the change
        history.finish("failed", done["message"] if done["status"] == "refused" else CHANGED)
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)

    gone, freed = done["removed_refs"], done["space_freed"]
    channel.emit("phase", phase="verifying", cancellable=False)
    _step(channel, history, "remove", "done" if ref in gone else "failed", freed if ref in gone else 0)
    if ref in gone and done["unused_refs"]:
        _step(channel, history, "unused_runtimes",
              "done" if set(done["unused_refs"]) <= set(gone) else "failed")
    if done["status"] == "failed":
        status, code = ("interrupted", Exit.INTERRUPTED) if gone else ("failed", Exit.FAILED)
        reason = f"The removal did not finish: {done['message']}"
        history.finish(status, f"{reason} {done['state']}", freed)
        return _finish(channel, code, status, reason, state=done["state"])

    trashed, failed = _trash_user_data(user_data, user, channel, history)
    history.finish("done", space_freed=freed)
    return _finish(channel, Exit.OK, "done", "Removed.", removed=sorted(r.split("/")[1] for r in gone),
                   space_freed=freed, trashed=trashed, user_data_failed=failed,
                   trash_note="moved to Trash; empty Trash to free it" if trashed else "")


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
    if sim.in_use_by:  # also libflatpak's own guard, but name the apps before anything is tried
        users = ", ".join(sorted(i.name for i in sim.in_use_by))
        return {"status": "refused", "message": f"{item.name} is still used by {users}."}
    if hits := protected.check((item, *sim.unused_refs), machine):
        names = ", ".join(h.item.name for h in hits)
        return {"status": "refused", "message": f"This would remove something the computer needs: {names}."}
    if fingerprint(item, plan.mode, sim) != plan.fingerprint:
        return {"status": "changed", "message": CHANGED}
    if not remove:
        return {"status": "ok"}

    unused = [i.flatpak.ref for i in sim.unused_refs]
    free_before = shutil.disk_usage(measured if measured.exists() else "/").free
    message = ""
    try:
        backend.execute(item)
    except PreviewChanged:  # libflatpak planned more than the Preview showed; it removed nothing
        return {"status": "changed", "message": CHANGED}
    except FlatpakFailed as error:
        message = str(error)
    except Exception as error:  # a GLib.Error from outside the transaction, say
        message = str(error)
    left = backend.still_installed([ref, *unused], plan.per_user)  # truth from a fresh read
    gone = [r for r in (ref, *unused) if r not in left]
    if not message and ref in left:
        message = "The removal finished but the Flatpak is still installed."
    freed = max(shutil.disk_usage(measured if measured.exists() else "/").free - free_before, 0)
    return {"status": "failed" if message else "done", "message": message, "removed_refs": gone,
            "unused_refs": unused, "space_freed": freed, "state": _state(ref, unused, gone)}


def _state(ref: str, unused: list[str], gone: list[str]) -> str:
    """Where the installation stands after a failure, in plain words."""
    everything = [ref, *unused]
    if not gone:
        return "Nothing was removed."
    if len(gone) == len(everything):
        return "Everything was removed."
    names = ", ".join(r.split("/")[1] for r in everything if r not in gone)
    return f"Partly removed. Still installed: {names}."


def _libflatpak(plan: Plan, test_root: Path | None, environ: Mapping[str, str]):
    """(installations, transactions) for this plan: only the installation kind it names, so the
    root helper never looks at a user installation and the user's child never at the system one.
    Both are called where the work runs, after the child has set its environment."""
    transactions = None
    provide = lambda: load_installations(system=not plan.per_user, user=plan.per_user)  # noqa: E731
    if test_root and TEST_FLATPAK_VAR in environ:  # test mode never runs as root
        from tests.support.fake_flatpak import state_providers

        provide, transactions = state_providers(environ[TEST_FLATPAK_VAR])
    return (lambda: [i for i in provide() if i.get_is_user() == plan.per_user]), transactions


def _child_env(user: UserSide) -> dict[str, str]:
    """The whole environment of the per-user child: libflatpak finds the user installation
    from FLATPAK_USER_DIR, never from root's or the caller's variables."""
    return {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
            "XDG_DATA_HOME": str(user.home / ".local/share"), "XDG_CACHE_HOME": str(user.home / ".cache"),
            "XDG_CONFIG_HOME": str(user.home / ".config"),
            "FLATPAK_USER_DIR": str(user.home / ".local/share/flatpak"), "LC_ALL": "C.UTF-8"}
