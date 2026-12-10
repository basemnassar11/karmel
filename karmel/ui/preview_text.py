"""The text of the Removal Preview, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import CleanupKind, CleanupStep, LeftoverEntry, Preview
from karmel.i18n import _

ORPHANS_HEADING = _("Removed along with it")
DEPENDENTS_HEADING = _("These apps will also be removed")
LEFTOVERS_HEADING = _("Leftover User Data")
CLEANUP_HEADING = _("Cleanup")

_STEP_TITLES = {
    CleanupKind.UNUSED_PACKAGES: _("Remove unused packages"),
    CleanupKind.LEFTOVER_CONFIG: _("Remove leftover configuration"),
    CleanupKind.PACKAGE_CACHE: _("Clear the package cache"),
    CleanupKind.LAUNCHERS_AND_ICONS: _("Remove its launcher, autostart entry and unused icons"),
    CleanupKind.UNUSED_RUNTIMES: _("Remove unused runtimes"),
}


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
    """One plain-language line per Protected Item the Removal would take, or why it cannot go,
    and one naming what still uses the item."""
    if preview.cannot_remove:
        return [preview.cannot_remove]
    lines = [f"{h.item.name}: {' '.join(h.reasons)}" for h in preview.protected_hits]
    if preview.in_use_by:
        users = ", ".join(i.name for i in preview.in_use_by)
        lines.append(_("{name} is still used by {users}. Remove those first.").format(
            name=preview.item.name, users=users))
    return lines


def file_lines(preview: Preview) -> list[str]:
    """One line per file or directory the item itself is, saying whether it goes to the Trash."""
    return [
        f"{f.path} " + (_("(moved to Trash; empty Trash to free it)") if f.to_trash else _("(deleted)"))
        for f in preview.files
    ]


def space_text(preview: Preview) -> str:
    return _("About {size} will be freed").format(size=GLib.format_size(preview.space_freed))


def leftover_text(entry: LeftoverEntry) -> tuple[str, str]:
    """Title and subtitle of a Leftover User Data row: the full path, then the size."""
    return str(entry.path), GLib.format_size(entry.size)


def cleanup_step_text(step: CleanupStep) -> tuple[str, str]:
    """Title and subtitle of a Cleanup Step row; a skipped step says why instead of what."""
    title = _STEP_TITLES[step.kind]
    if step.skipped:
        why = " ".join(f"{h.item.name}: {' '.join(h.reasons)}" for h in step.protected_hits)
        return title, _("Skipped. {why}").format(why=why)
    if not step.entries:
        return title, _("Nothing to remove")
    # ponytail: no ngettext until translations start.
    count = _("1 item") if len(step.entries) == 1 else _("{n} items").format(n=len(step.entries))
    return title, _("{count}, {size}").format(count=count, size=GLib.format_size(step.size))
