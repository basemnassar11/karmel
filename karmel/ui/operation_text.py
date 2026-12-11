"""The words of a running or finished Operation, kept free of widgets so they can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.helper.protocol import StepResult
from karmel.i18n import _
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.reasons import reason_text

CANCEL_BLOCKED_REASON = _("Stopping now could leave software half-removed")


@dataclass(frozen=True)
class ResultText:
    title: str
    description: str
    replan: bool = False  # show a fresh Preview
    retry: bool = False  # offer to try the same Operation again
    repair: bool = False  # offer to run Repair


STEP_NAMES = {  # every step name the helper reports, in summaries and in the History
    "unused_packages": _("Unused packages"),
    "leftover_config": _("Leftover configuration"),
    "package_cache": _("Package cache"),
    "unused_runtimes": _("Unused runtimes"),
    "old_snap_revisions": _("Old versions of other snaps"),
    "left_behind": _("Left-behind entries"),
    "launchers_and_icons": _("Remove launcher, autostart entry and icons"),
    "refresh_caches": _("Refresh the desktop and icon caches"),
    "keep": _("Keep unticked dependencies"),
    "remove": _("Remove"),
    "configure": _("Finish interrupted changes"),
    "fix-broken": _("Fix broken dependencies"),
    "user_data": _("Move Leftover User Data to the Trash"),
    "install": _("Install"),
    "mark_automatic": _("Mark dependencies as installed automatically"),
    "restore_snapshot": _("Restore the backup of its data"),
}


def freed_text(space_freed: int) -> str:
    """Measured space freed. A negative figure (the disk filled up meanwhile) is not shown as such."""
    if space_freed < 0:
        return _("less than 0.1 MB freed")
    return _("{size} freed").format(size=GLib.format_size(space_freed)) if space_freed else _("no space freed")


def step_name(name: str) -> str:
    return STEP_NAMES.get(name) or name.replace("_", " ").replace("-", " ").capitalize()  # never the raw wire name


def step_line(step: StepResult) -> str:
    """One Cleanup Step in the summary: what it cleaned and what that freed, or why it did not run."""
    label = step_name(step.name)
    reason = reason_text(step.code, step.params, step.reason)
    if step.outcome == "skipped":
        return _("{step}: skipped. {reason}").format(step=label, reason=reason)
    if step.outcome == "failed":
        return _("{step}: failed. {reason}").format(step=label, reason=reason)
    if not step.cleaned:
        return _("{step}: nothing to clean").format(step=label)
    # ponytail: a long list (a package cache) is counted, not listed.
    cleaned = ", ".join(step.cleaned) if len(step.cleaned) <= 5 else _("{n} items").format(n=len(step.cleaned))
    return _("{step}: {cleaned} ({freed})").format(
        step=label, cleaned=cleaned, freed=freed_text(step.space_freed))


def phase_text(phase: str) -> str:
    return {
        "changing": _("Removing software…"),
        "verifying": _("Checking that it is gone…"),
        "cleaning": _("Cleaning up…"),
    }.get(phase, _("Checking that nothing has changed…"))


def cancel_state(cancellable: bool) -> tuple[bool, str]:
    """Whether the Cancel button works, and the reason to show when it does not."""
    return (True, "") if cancellable else (False, CANCEL_BLOCKED_REASON)


def result_text(outcome: Outcome) -> ResultText:
    kind = outcome.kind
    if kind is OutcomeKind.DONE:
        n = len(outcome.removed)
        # ponytail: no ngettext until translations start.
        names = ", ".join(outcome.removed)
        if n == 0:
            removed = _("No items were removed.")
        elif n == 1:
            removed = _("1 item was removed ({names}).").format(names=names)
        else:
            removed = _("{n} items were removed ({names}).").format(n=n, names=names)
        freed = (_("{size} was freed.").format(size=GLib.format_size(outcome.space_freed))
                 if outcome.space_freed > 0 else _("No space was freed."))
        # The Removal is done whatever its Cleanup Steps did; each step says what it did.
        lines = [f"{removed} {freed}", *(step_line(s) for s in outcome.steps)]
        if outcome.stopped_after:
            lines.append(_("Stopped by you after step {n}. The steps after it did not run.").format(n=outcome.stopped_after))
        if outcome.trashed:
            lines.append(_("Leftover User Data: moved to Trash; empty Trash to free it."))
        if outcome.files_trashed:
            lines.append(_("Files and launchers: moved to Trash; empty Trash to free it."))
        if outcome.files_failed:
            lines.append(_("Could not remove: {paths}.").format(paths=", ".join(outcome.files_failed)))
        if outcome.trash_failed:
            lines.append(_("Could not move to Trash: {paths}.").format(paths=", ".join(outcome.trash_failed)))
        return ResultText(_("Removed"), "\n".join(lines))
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
                reason=reason_text(outcome.code, outcome.params, outcome.message)),
            retry=True)
    if kind is OutcomeKind.BROKEN:
        return ResultText(_("The package system needs repair"),
                          f"{outcome.message} {outcome.state}".strip(), repair=True)
    if kind is OutcomeKind.REFUSED:
        return ResultText(
            _("Karmel could not remove this"),
            _("{reason} Nothing changed.").format(reason=reason_text(outcome.code, outcome.params, outcome.message)))
    title = (_("The removal stopped part way") if kind is OutcomeKind.INTERRUPTED
             else _("The removal did not finish"))
    return ResultText(title, f"{outcome.message} {outcome.state}".strip(),
                      repair=kind is OutcomeKind.INTERRUPTED)
