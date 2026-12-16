"""The text of the Removal Preview, kept free of widgets so it can be tested."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from karmel.core.model import (
    CleanupEntry, CleanupKind, CleanupStep, InstalledItem, LeftoverEntry, Preview,
)
from karmel.i18n import _
from karmel.ui.row_text import format_size

SELECTED_HEADING = _("Selected items")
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
    CleanupKind.OLD_SNAP_REVISIONS: _("Old versions of other snaps"),
    CleanupKind.LEFT_BEHIND: _("Remove left-behind entries"),
}


@dataclass(frozen=True)
class ConfirmText:
    label: str
    sensitive: bool
    reason: str


def preview_header(items: Sequence[InstalledItem]) -> tuple[str, str]:
    """Title and subtitle for the Preview dialog header."""
    if len(items) == 1:
        return items[0].display_name or items[0].name, items[0].source.label
    sources = ", ".join(dict.fromkeys(i.source.label for i in items))
    return _("Remove {n} items").format(n=len(items)), sources


def confirm_text(preview: Preview) -> ConfirmText:
    """The confirm button names the total; every Source can be removed."""
    if preview.refused:
        if preview.protected_hits:
            reason = _("Karmel will not remove this: the computer needs something it would take.")
        elif preview.cannot_remove or preview.cannot_remove_items:
            reason = _("Karmel will not remove this: at least one selected item cannot be removed safely.")
        else:
            reason = _("Karmel will not remove this: other apps need it.")
        return ConfirmText(_("Remove"), sensitive=False, reason=reason)
    n = preview.total_count
    # ponytail: two strings instead of ngettext; add ngettext when translations start.
    label = _("Remove 1 item") if n == 1 else _("Remove {n} items").format(n=n)
    return ConfirmText(label, sensitive=True, reason=_("An administrator will be asked to approve this"))


def refusal_lines(preview: Preview) -> list[str]:
    """One plain-language line per Protected Item, cannot-remove item, or active dependent user."""
    lines: list[str] = []
    if preview.cannot_remove_items:
        for name, why in preview.cannot_remove_items:
            lines.append(f"{name}: {why}" if len(preview.selected_items) > 1 else why)
    elif preview.cannot_remove:
        lines.append(preview.cannot_remove)
    lines.extend(
        f"{h.item.display_name or h.item.name}: {' '.join(h.reasons)}"
        for h in preview.protected_hits)
    if preview.used_by_items:
        for name, users in preview.used_by_items:
            lines.append(_("{name} is still used by {users}, which would stop working. Remove those first.")
                         .format(name=name, users=", ".join(users)))
    elif preview.used_by:
        lines.append(_("{name} is still used by {users}, which would stop working. Remove those first.")
                     .format(name=preview.item.name, users=", ".join(preview.used_by)))
    return lines


def file_lines(preview: Preview) -> list[str]:
    """One line per file or directory the item itself is, saying whether it goes to the Trash."""
    return [
        (_("{path} (moved to Trash; empty Trash to free it)")
         if f.to_trash else _("{path} (deleted)")).format(path=f.path)
        for f in preview.files
    ]


def space_text(preview: Preview) -> str:
    return _("About {size} will be freed").format(size=format_size(preview.space_freed))


def trash_text(preview: Preview) -> str:
    """What goes to the Trash instead of being deleted: it frees no space until it is emptied."""
    if preview.trashed_size <= 0:
        return ""
    return _("{size} will be moved to the Trash; empty Trash to free it.").format(
        size=format_size(preview.trashed_size))


def space_summary(preview: Preview) -> str:
    """The estimate of space freed (deleted files only), then what goes to the Trash apart."""
    trash = trash_text(preview)
    if trash and preview.space_freed <= 0:
        return trash
    return f"{space_text(preview)}. {trash}" if trash else space_text(preview)


def leftover_text(entry: LeftoverEntry) -> tuple[str, str]:
    """Title and subtitle of a Leftover User Data row: the full path, then the size."""
    return str(entry.path), format_size(entry.size)


def cleanup_entry_text(entry: CleanupEntry) -> tuple[str, str]:
    """Title and subtitle of a Cleanup Step's entry: the name, then its detail and size."""
    size = format_size(entry.size)
    if entry.detail and entry.size <= 0:
        return entry.name, entry.detail  # a link or entry has no size worth showing
    return entry.name, f"{entry.detail} \u00b7 {size}" if entry.detail else size


def cleanup_step_text(step: CleanupStep) -> tuple[str, str]:
    """Title and subtitle of a Cleanup Step row; a skipped step says why instead of what."""
    title = _STEP_TITLES[step.kind]
    if step.skipped:
        why = " ".join(
            f"{h.item.display_name or h.item.name}: {' '.join(h.reasons)}"
            for h in step.protected_hits)
        return title, _("Skipped. {why}").format(why=why)
    if not step.entries:
        return title, _("Nothing to remove")
    # ponytail: no ngettext until translations start.
    count = _("1 item") if len(step.entries) == 1 else _("{n} items").format(n=len(step.entries))
    if step.kind is CleanupKind.LEFT_BEHIND:
        return title, count
    text = _("{count}, {size}").format(count=count, size=format_size(step.size))
    if step.kind is CleanupKind.OLD_SNAP_REVISIONS:
        text += " " + _("Those snaps cannot roll back to an earlier version afterwards.")
    return title, text
