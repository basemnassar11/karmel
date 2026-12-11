"""The words of the Repair Preview and of how a Repair ended, kept free of widgets."""

from __future__ import annotations

from karmel.core.repair import RepairPreview
from karmel.i18n import _
from karmel.ui.reasons import reason_text
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_text import ResultText
from karmel.ui.preview_text import ConfirmText

FINISH_HEADING = _("Finish interrupted changes")
INSTALL_HEADING = _("Fixing dependencies will install")
REMOVE_HEADING = _("Fixing dependencies will remove")
REFUSAL_HEADING = _("Karmel will not repair this")


def repair_sections(preview: RepairPreview) -> list[tuple[str, list[str]]]:
    """(heading, lines) for each part of the Repair Preview that has something in it."""
    sim = preview.simulation
    refusal = [f"{h.item.name}: {' '.join(h.reasons)}" for h in preview.protected_hits]
    if sim.unresolved:
        refusal.append(_("The dependencies cannot be fixed automatically: {why}").format(why=sim.unresolved))
    sections = [
        (REFUSAL_HEADING, refusal),
        (FINISH_HEADING, list(sim.interrupted)),
        (INSTALL_HEADING, [f"{name} {version}" for name, version in sim.installs]),
        (REMOVE_HEADING, [f"{i.name} {i.version}" for i in sim.removals]),
    ]
    return [(heading, lines) for heading, lines in sections if lines]


def repair_confirm_text(preview: RepairPreview) -> ConfirmText:
    if preview.refused:
        reason = (
            _("Karmel will not repair this: the fix would take something the computer needs.")
            if preview.protected_hits else
            _("Karmel will not repair this: the dependencies cannot be fixed automatically."))
        return ConfirmText(_("Run Repair"), sensitive=False, reason=reason)
    if not preview.simulation.needed:
        return ConfirmText(_("Run Repair"), sensitive=False, reason=_("Nothing needs repair."))
    return ConfirmText(_("Run Repair"), sensitive=True,
                       reason=_("An administrator will be asked to approve this"))


def repair_phase_text(phase: str) -> str:
    return {
        "changing": _("Repairing the package system…"),
        "verifying": _("Checking that it is repaired…"),
    }.get(phase, _("Checking that nothing has changed…"))


def repair_result_text(outcome: Outcome) -> ResultText:
    kind = outcome.kind
    if kind is OutcomeKind.DONE:
        removed = (" " + _("Removed: {names}.").format(names=", ".join(outcome.removed))
                   if outcome.removed else "")
        return ResultText(_("Repaired"), _("The package system is in good order again.") + removed)
    if kind in (OutcomeKind.DISMISSED, OutcomeKind.NOT_AUTHORIZED, OutcomeKind.UNAVAILABLE):
        return ResultText(_("Nothing changed"), outcome.message)
    if kind is OutcomeKind.CHANGED:
        return ResultText(
            _("The system changed"),
            _("Something changed since the preview, so nothing was repaired. Here is a fresh preview."),
            replan=True)
    if kind is OutcomeKind.CANCELLED:
        return ResultText(_("Cancelled"), _("Nothing was changed."))
    if kind is OutcomeKind.LOCK_BUSY:
        return ResultText(
            _("Another program is busy"),
            _("{reason} Nothing changed. Wait for it to finish, then try again.").format(
                reason=reason_text(outcome.code, outcome.params, outcome.message)),
            retry=True)
    if kind is OutcomeKind.REFUSED:
        return ResultText(_("Karmel could not repair this"),
                          _("{reason} Nothing changed.").format(reason=reason_text(outcome.code, outcome.params, outcome.message)))
    return ResultText(_("The repair did not finish"), f"{outcome.message} {outcome.state}".strip())
