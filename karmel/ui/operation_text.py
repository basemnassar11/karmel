"""The words of a running or finished Operation, kept free of widgets so they can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.i18n import _
from karmel.launcher import Outcome, OutcomeKind

CANCEL_BLOCKED_REASON = _("Stopping now could leave software half-removed")


@dataclass(frozen=True)
class ResultText:
    title: str
    description: str
    replan: bool = False  # show a fresh Preview
    retry: bool = False  # offer to try the same Operation again
    repair: bool = False  # offer to run Repair


def phase_text(phase: str) -> str:
    return {
        "changing": _("Removing software…"),
        "verifying": _("Checking that it is gone…"),
    }.get(phase, _("Checking that nothing has changed…"))


def cancel_state(cancellable: bool) -> tuple[bool, str]:
    """Whether the Cancel button works, and the reason to show when it does not."""
    return (True, "") if cancellable else (False, CANCEL_BLOCKED_REASON)


def result_text(outcome: Outcome) -> ResultText:
    kind = outcome.kind
    if kind is OutcomeKind.DONE:
        n = len(outcome.removed)
        # ponytail: no ngettext until translations start.
        removed = _("1 item was removed.") if n == 1 else _("{n} items were removed.").format(n=n)
        freed = (_("{size} was freed.").format(size=GLib.format_size(outcome.space_freed))
                 if outcome.space_freed > 0 else _("No space was freed."))
        text = f"{removed} {freed}"
        if outcome.trashed:
            text += " " + _("Leftover User Data: moved to Trash; empty Trash to free it.")
        if outcome.files_trashed:
            text += " " + _("Files and launchers: moved to Trash; empty Trash to free it.")
        if outcome.files_failed:
            text += " " + _("Could not remove: {paths}.").format(paths=", ".join(outcome.files_failed))
        if outcome.trash_failed:
            text += " " + _("Could not move to Trash: {paths}.").format(paths=", ".join(outcome.trash_failed))
        return ResultText(_("Removed"), text)
    if kind in (OutcomeKind.DISMISSED, OutcomeKind.NOT_AUTHORIZED, OutcomeKind.UNAVAILABLE):
        return ResultText(_("Nothing changed"), outcome.message)
    if kind is OutcomeKind.CHANGED:
        return ResultText(
            _("The system changed"),
            _("Something changed since the preview, so nothing was removed. "
              "Here is a fresh preview."),
            replan=True)
    if kind is OutcomeKind.CANCELLED:
        return ResultText(_("Cancelled"), _("Nothing was changed."))
    if kind is OutcomeKind.LOCK_BUSY:
        return ResultText(
            _("Another program is busy"),
            _("{reason} Nothing changed. Wait for it to finish, then try again.").format(
                reason=outcome.message),
            retry=True)
    if kind is OutcomeKind.BROKEN:
        return ResultText(_("The package system needs repair"),
                          f"{outcome.message} {outcome.state}".strip(), repair=True)
    if kind is OutcomeKind.REFUSED:
        return ResultText(
            _("Karmel could not remove this"),
            _("{reason} Nothing changed.").format(reason=outcome.message))
    title = (_("The removal stopped part way") if kind is OutcomeKind.INTERRUPTED
             else _("The removal did not finish"))
    return ResultText(title, f"{outcome.message} {outcome.state}".strip(),
                      repair=kind is OutcomeKind.INTERRUPTED)
