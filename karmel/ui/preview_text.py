"""The text of the Removal Preview, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import CleanupStep, LeftoverEntry, Preview
from karmel.i18n import _

ORPHANS_HEADING = _("Removed along with it")
DEPENDENTS_HEADING = _("These apps will also be removed")
LEFTOVERS_HEADING = _("Leftover User Data")
CLEANUP_HEADING = _("Cleanup")


@dataclass(frozen=True)
class ConfirmText:
    label: str
    sensitive: bool
    reason: str


def confirm_text(preview: Preview) -> ConfirmText:
    """The confirm button names the total. Disabled until Removal itself exists."""
    if preview.refused:
        return ConfirmText(
            _("Remove"), sensitive=False,
            reason=_("Karmel will not remove this: the computer needs something it would take."))
    n = preview.total_count
    # ponytail: two strings instead of ngettext; add ngettext when translations start.
    label = _("Remove 1 item") if n == 1 else _("Remove {n} items").format(n=n)
    return ConfirmText(label, sensitive=False, reason=_("Removal arrives in a later version"))


def refusal_lines(preview: Preview) -> list[str]:
    """One plain-language line per Protected Item the Removal would take, and one naming
    what still uses the item."""
    lines = [f"{h.item.name}: {' '.join(h.reasons)}" for h in preview.protected_hits]
    if preview.in_use_by:
        users = ", ".join(i.name for i in preview.in_use_by)
        lines.append(_("{name} is still used by {users}. Remove those first.").format(
            name=preview.item.name, users=users))
    return lines


def space_text(preview: Preview) -> str:
    return _("About {size} will be freed").format(size=GLib.format_size(preview.space_freed))


def leftover_text(entry: LeftoverEntry) -> tuple[str, str]:
    """Title and subtitle of a Leftover User Data row: the full path, then the size."""
    return str(entry.path), GLib.format_size(entry.size)


def cleanup_step_text(step: CleanupStep) -> tuple[str, str]:
    """Title and subtitle of a Cleanup Step row: its name, then what it removes and the space."""
    names = ", ".join(i.name for i in step.items)
    return step.name, f"{names} ({GLib.format_size(step.space_freed)})"
