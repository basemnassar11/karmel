"""The text of the Removal Preview, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import LeftoverEntry, Preview, Source
from karmel.i18n import _

ORPHANS_HEADING = _("Removed along with it")
DEPENDENTS_HEADING = _("These apps will also be removed")
LEFTOVERS_HEADING = _("Leftover User Data")


@dataclass(frozen=True)
class ConfirmText:
    label: str
    sensitive: bool
    reason: str


def confirm_text(preview: Preview) -> ConfirmText:
    """The confirm button names the total. Only APT Removals exist so far."""
    if preview.refused:
        return ConfirmText(
            _("Remove"), sensitive=False,
            reason=_("Karmel will not remove this: the computer needs something it would take."))
    n = preview.total_count
    # ponytail: two strings instead of ngettext; add ngettext when translations start.
    label = _("Remove 1 item") if n == 1 else _("Remove {n} items").format(n=n)
    if preview.item.source is not Source.APT:
        return ConfirmText(label, sensitive=False, reason=_("Removal arrives in a later version"))
    return ConfirmText(label, sensitive=True, reason=_("An administrator will be asked to approve this"))


def refusal_lines(preview: Preview) -> list[str]:
    """One plain-language line per Protected Item the Removal would take."""
    return [f"{h.item.name}: {' '.join(h.reasons)}" for h in preview.protected_hits]


def space_text(preview: Preview) -> str:
    return _("About {size} will be freed").format(size=GLib.format_size(preview.space_freed))


def leftover_text(entry: LeftoverEntry) -> tuple[str, str]:
    """Title and subtitle of a Leftover User Data row: the full path, then the size."""
    return str(entry.path), GLib.format_size(entry.size)
