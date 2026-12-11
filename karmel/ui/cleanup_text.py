"""The words of the "Clean up system" Preview and of how it ended, kept free of widgets.

The step rows and the per-step summary lines are the Removal's own (preview_text, operation_text).
"""

from __future__ import annotations

from karmel.core.model import CleanupKind
from karmel.core.system_cleanup import CleanupPreview
from karmel.i18n import _
from karmel.ui.reasons import reason_text
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_text import ResultText, result_text, step_line
from karmel.ui.preview_text import ConfirmText
from karmel.ui.row_text import format_size


def ticked_steps(preview: CleanupPreview, ticks: dict[CleanupKind, bool]) -> list[CleanupKind]:
    """The steps to send: those still ticked (every one is by default), and a step skipped for a
    Protected Item too, so the summary can say so. A step with nothing to clean is left out."""
    return [s.kind for s in preview.steps if s.entries and (s.skipped or ticks.get(s.kind, True))]


def cleanup_confirm_text(preview: CleanupPreview, ticks: dict[CleanupKind, bool]) -> ConfirmText:
    if not any(s.entries and s.ticked and ticks.get(s.kind, True) for s in preview.steps):
        return ConfirmText(_("Clean up system"), sensitive=False, reason=_("There is nothing to clean up."))
    return ConfirmText(_("Clean up system"), sensitive=True,
                       reason=_("An administrator will be asked to approve this"))


def cleanup_space_text(preview: CleanupPreview, ticks: dict[CleanupKind, bool]) -> str:
    """The estimate for the steps still ticked."""
    size = sum(max(0, s.size) for s in preview.steps if s.ticked and ticks.get(s.kind, True))
    return _("About {size} will be freed").format(size=format_size(size))


def cleanup_phase_text(phase: str) -> str:
    return {
        "changing": _("Cleaning up…"),
    }.get(phase, _("Checking that nothing has changed…"))


def cleanup_result_text(outcome: Outcome) -> ResultText:
    kind = outcome.kind
    if kind is OutcomeKind.DONE:
        freed = (_("{size} was freed.").format(size=format_size(outcome.space_freed))
                 if outcome.space_freed > 0 else _("No space was freed."))
        lines = [freed, *(step_line(s) for s in outcome.steps)]
        if outcome.stopped_after:
            lines.append(_("Stopped by you after step {n}. The steps after it did not run.").format(n=outcome.stopped_after))
        return ResultText(_("Cleaned up"), "\n".join(lines))
    if kind is OutcomeKind.CHANGED:
        return ResultText(
            _("The system changed"),
            _("Something changed since the preview, so nothing was cleaned up. Here is a fresh preview."),
            replan=True)
    if kind is OutcomeKind.REFUSED:
        return ResultText(_("Karmel could not clean up"), _("{reason} Nothing changed.").format(reason=reason_text(outcome.code, outcome.params, outcome.message)))
    if kind in (OutcomeKind.FAILED, OutcomeKind.INTERRUPTED, OutcomeKind.BROKEN):
        return ResultText(_("The cleanup did not finish"), f"{outcome.message} {outcome.state}".strip())
    return result_text(outcome)  # dismissed, not authorised, cancelled, another program busy: the same words
