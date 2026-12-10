"""The text of the Removal Preview, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import LeftoverEntry, Preview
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
    """One plain-language line per Protected Item the Removal would take, or why it cannot go."""
    if preview.cannot_remove:
        return [preview.cannot_remove]
    return [f"{h.item.name}: {' '.join(h.reasons)}" for h in preview.protected_hits]


def file_lines(preview: Preview) -> list[str]:
    """One line per file or directory the Removal takes, saying whether it goes to the Trash."""
    return [
        f"{f.path} " + (_("(moved to Trash; empty Trash to free it)") if f.to_trash else _("(deleted)"))
        for f in (*preview.files, *preview.cleanup_files)
    ]


def space_text(preview: Preview) -> str:
    return _("About {size} will be freed").format(size=GLib.format_size(preview.space_freed))


def leftover_text(entry: LeftoverEntry) -> tuple[str, str]:
    """Title and subtitle of a Leftover User Data row: the full path, then the size."""
    return str(entry.path), GLib.format_size(entry.size)
