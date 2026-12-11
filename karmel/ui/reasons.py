"""The helper's reasons in the user's language: a stable code and its parameters, from the helper's result
or step. The helper's own English text stays as the fallback (an unknown code, a missing parameter), so a
newer helper's reason is never lost on an older window."""

from __future__ import annotations

from karmel.i18n import _

REASONS = {
    "protected": _("This would remove something the computer needs: {names}."),
    "lock_busy": _("Another program is installing or removing software."),
    "unsafe_state": _("The package system is not in a state to change safely. {problem}"),
    "still_there": _("Still there afterwards: {names}."),
}


def reason_text(code: str, params: dict, fallback: str) -> str:
    template = REASONS.get(code)
    if template is None or not isinstance(params, dict):
        return fallback
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError, TypeError):
        return fallback
