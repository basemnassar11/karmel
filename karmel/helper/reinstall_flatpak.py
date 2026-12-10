"""A Flatpak Reinstall inside the helper: look again, install from the same remote through one
libflatpak transaction, verify.

The same split as flatpak_remove.py: a system installation is changed in the root helper, a
per-user one only by the `run_as_user` child (the root helper never loads it). Both run `_do`,
once to check (nothing changes) and once to install, so the Preview's checks run again in the
process that makes the change. The transaction is asked (`ready`) before it changes anything
and may only plan the ref and the runtimes it needs.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from karmel.backends.flatpak import FlatpakBackend, PreviewChanged
from karmel.core.reinstall import refusal, reinstall_fingerprint
from karmel.helper.channel import Channel
from karmel.helper.flatpak_remove import CHANGED, _child_env, _libflatpak
from karmel.helper.main import UserSide, _cancelled, _finish, _step
from karmel.helper.protocol import Exit, Plan, PlanRejected
from karmel.history import HistoryEntry, HistoryWriter


def reinstall_flatpak(plan: Plan, entry: HistoryEntry, details: dict, channel: Channel, history: HistoryWriter,
                      user: UserSide, test_root: Path | None, environ: Mapping[str, str]) -> Exit:
    ref = plan.items[0]
    app_id = ref.split("/")[1]
    channel.emit("phase", phase="preparing", cancellable=True)
    installations, transactions = _libflatpak(plan.per_user, test_root, environ)

    def attempt(install: bool) -> dict:
        def work() -> dict:  # runs as root for a system installation, as the user for a user one
            return _do(plan, entry, details, installations, transactions, install)

        if not plan.per_user:
            return work()
        from karmel.helper.privdrop import run_as_user  # the one way to act as the user

        return run_as_user(user.uid, user.home, work, _child_env(user))

    try:
        verdict = attempt(install=False)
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
        done = attempt(install=True)
    except Exception as error:  # it may have changed things before it died
        reason = f"The installation did not finish: {error}"
        _step(channel, history, "install", "failed")
        history.finish("interrupted", reason)
        return _finish(channel, Exit.INTERRUPTED, "interrupted", reason)
    if done["status"] in ("refused", "changed"):  # the system moved between the check and the change
        history.finish("failed", CHANGED)
        return _finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)

    channel.emit("phase", phase="verifying", cancellable=False)
    if done["status"] == "failed":
        reason = f"The installation did not finish: {done['message']}"
        _step(channel, history, "install", "failed")
        history.finish("failed", f"{reason} {done['state']}")
        return _finish(channel, Exit.FAILED, "failed", reason, state=done["state"])
    _step(channel, history, "install", "done")
    history.finish("done")
    return _finish(channel, Exit.OK, "done", "Reinstalled.", installed=[app_id])


def _do(plan: Plan, entry: HistoryEntry, details: dict, installations, transactions, install: bool) -> dict:
    """Check (and with `install`, then install) the plan's ref in the one installation it names.
    Returns a JSON-able verdict: status ok/refused/changed (and done/failed after installing)."""
    backend = FlatpakBackend(installations, transactions, read_catalogs=False)
    ref = plan.items[0]
    offer = backend.offer(ref, details)  # a fresh read: installed? still offered by that remote?
    if message := refusal(entry, offer):
        return {"status": "refused", "message": message}
    if reinstall_fingerprint(ref, "flatpak", offer) != plan.fingerprint:
        return {"status": "changed", "message": CHANGED}
    if not install:
        return {"status": "ok"}

    message = ""
    try:
        backend.install(ref, details["origin"], plan.per_user)
    except PreviewChanged:  # libflatpak planned more than the Preview allowed; it installed nothing
        return {"status": "changed", "message": CHANGED}
    except Exception as error:  # FlatpakFailed, or a GLib.Error from outside the transaction
        message = str(error)
    if not backend.still_installed([ref], plan.per_user):  # success only once libflatpak lists it
        message = message or "The installation finished but the Flatpak is not installed."
        return {"status": "failed", "message": message, "state": f"{entry.items[0].split('/')[1]} is not installed."}
    return {"status": "done"}
