"""The words of the Reinstall Preview and of how a Reinstall ended, kept free of widgets."""

from __future__ import annotations

from karmel.core.reinstall import ReinstallPreview
from karmel.i18n import _
from karmel.ui.reasons import reason_text
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_text import ResultText
from karmel.ui.preview_text import ConfirmText

INSTALL_HEADING = _("Will be installed")
DEPENDENCIES_HEADING = _("Installed along with it, and marked as installed automatically")
NOTES_HEADING = _("Please note")
REFUSAL_HEADING = _("Karmel will not reinstall this")
SNAPSHOT_LABEL = _("Restore the backup of its data that snapd still has")


def reinstall_sections(preview: ReinstallPreview) -> list[tuple[str, list[str]]]:
    """(heading, lines) for each part of the Reinstall Preview that has something in it."""
    offer = preview.offer
    install = []
    if offer and offer.offered:
        where = offer.where or _("the same repositories")
        install = [(_("{name} {version} from {where}") if offer.version else _("{name} from {where}")).format(
            name=preview.name, version=offer.version, where=where)]
    sections = [
        (REFUSAL_HEADING, [preview.refused] if preview.refused else []),
        (INSTALL_HEADING, [] if preview.refused else install),
        (DEPENDENCIES_HEADING, [] if preview.refused or not offer else list(offer.dependencies)),
        (NOTES_HEADING, list(preview.warnings)),
    ]
    return [(heading, lines) for heading, lines in sections if lines]


def reinstall_confirm_text(preview: ReinstallPreview) -> ConfirmText:
    if preview.refused:
        return ConfirmText(_("Reinstall"), sensitive=False, reason=preview.refused)
    return ConfirmText(_("Reinstall {name}").format(name=preview.name), sensitive=True,
                       reason=_("An administrator will be asked to approve this"))


def reinstall_phase_text(phase: str) -> str:
    return {
        "downloading": _("Downloading…"),
        "changing": _("Installing…"),
        "verifying": _("Checking that it is installed…"),
    }.get(phase, _("Checking that nothing has changed…"))


def reinstall_result_text(outcome: Outcome) -> ResultText:
    kind = outcome.kind
    if kind is OutcomeKind.DONE:
        lines = ([_("Installed: {names}.").format(names=", ".join(outcome.installed))]
                 if outcome.installed else [])
        if outcome.restored:
            lines.append(_("Its backed-up data was restored."))
        if problem := outcome.message.removeprefix("Reinstalled.").strip():  # e.g. the backup could not be restored
            lines.append(problem)
        if not lines:
            lines.append(_("The item was reinstalled."))
        return ResultText(_("Reinstalled"), "\n".join(lines))
    if kind in (OutcomeKind.DISMISSED, OutcomeKind.NOT_AUTHORIZED, OutcomeKind.UNAVAILABLE):
        return ResultText(_("Nothing changed"), outcome.message)
    if kind is OutcomeKind.CHANGED:
        return ResultText(
            _("The system changed"),
            _("Something changed since the preview, so nothing was installed. Here is a fresh preview."),
            replan=True)
    if kind is OutcomeKind.CANCELLED:
        return ResultText(_("Cancelled"), _("Nothing was changed."))
    if kind is OutcomeKind.LOCK_BUSY:
        return ResultText(
            _("Another program is busy"),
            _("{reason} Nothing changed. Wait for it to finish, then try again.").format(reason=reason_text(outcome.code, outcome.params, outcome.message)),
            retry=True)
    if kind is OutcomeKind.BROKEN:
        return ResultText(_("The package system needs repair"),
                          f"{outcome.message} {outcome.state}".strip(), repair=True)
    if kind is OutcomeKind.REFUSED:
        return ResultText(_("Karmel could not reinstall this"),
                          _("{reason} Nothing changed.").format(reason=reason_text(outcome.code, outcome.params, outcome.message)))
    title = (_("The installation stopped part way") if kind is OutcomeKind.INTERRUPTED
             else _("The installation did not finish"))
    return ResultText(title, f"{outcome.message} {outcome.state}".strip(),
                      repair=kind is OutcomeKind.INTERRUPTED)
