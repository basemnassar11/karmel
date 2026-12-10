"""The words of the History screen, kept free of widgets so they can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.reinstall import FILE_SOURCES, blocked_reason
from karmel.history import HistoryEntry, HistoryStep
from karmel.i18n import _
from karmel.ui.operation_text import freed_text, step_name

EMPTY_TEXT = _("Nothing has been removed or cleaned up yet.")


@dataclass(frozen=True)
class EntryText:
    title: str
    subtitle: str  # when, who, how much space
    status: str
    details: tuple[str, ...]
    reinstallable: bool = False  # a finished removal the Source may still offer: the row gets "Reinstall"


def _kind_title(kind: str, items: str) -> str:
    return {
        "remove": _("Removed {items}"),
        "cleanup": _("Cleaned up the system"),
        "reinstall": _("Reinstalled {items}"),
        "repair": _("Repaired the package system"),
    }.get(kind, _("Operation on {items}")).format(items=items)


def _step_name(name: str) -> str:
    return {
        "keep": _("Keep unticked dependencies"), "remove": _("Remove"),
        "configure": _("Finish interrupted changes"), "fix-broken": _("Fix broken dependencies"),
        "user_data": _("Move Leftover User Data to the Trash"),
        "install": _("Install"), "mark_automatic": _("Mark dependencies as installed automatically"),
        "restore_snapshot": _("Restore the backup of its data"),
        "launchers_and_icons": _("Remove launcher, autostart entry and icons"),
        "refresh_caches": _("Refresh the desktop and icon caches"),
    }.get(name) or step_name(name)


def _status(entry: HistoryEntry) -> str:
    if entry.status == "done":
        return _("Done")
    if entry.status == "failed":
        return _("Failed: {reason}").format(reason=entry.reason) if entry.reason else _("Failed")
    if entry.status == "abandoned":
        return _("The system changed since the Preview. Nothing was changed.")
    if entry.status == "refused":
        return _("Refused: {reason} Nothing was changed.").format(reason=entry.reason)
    if entry.status == "stopped":
        return _("Stopped by you after step {n}").format(n=entry.stopped_after_step)
    if entry.reason:
        return _("Cut off before it finished: {reason}").format(reason=entry.reason)
    return _("Cut off before it finished. Run Repair to check the package system.")


def _step_line(step: HistoryStep) -> str:
    if step.outcome in ("skipped", "failed") and step.reason:
        outcome = _("skipped") if step.outcome == "skipped" else _("failed")
        return f"{_step_name(step.name)}: {outcome}. {step.reason}"
    outcome = _("done") if step.outcome == "done" else _("failed")
    line = f"{_step_name(step.name)}: {outcome}"
    if step.space_freed > 0:
        line += ", " + _("{size} freed").format(size=GLib.format_size(step.space_freed))
    elif step.space_freed < 0:
        line += ", " + freed_text(step.space_freed)
    if step.home_folder:
        line += " " + _("(in {folder})").format(folder=step.home_folder)
    return line


def describe_entry(entry: HistoryEntry) -> EntryText:
    when = entry.time.astimezone().strftime("%Y-%m-%d %H:%M")
    subtitle = _("{when} · {user}").format(when=when, user=entry.user.name)
    if entry.space_freed > 0:
        subtitle += " · " + _("{size} freed").format(size=GLib.format_size(entry.space_freed))
    details = []
    if entry.orphaned_dependencies:
        details.append(_("Removed along with it: {names}").format(
            names=", ".join(entry.orphaned_dependencies)))
    details.extend(_step_line(s) for s in entry.steps)
    removed = entry.kind == "remove" and entry.status == "done"
    if removed and entry.source in FILE_SOURCES:  # an AppImage or Manual Install says it cannot come back
        details.append(blocked_reason(entry))
    return EntryText(_kind_title(entry.kind, ", ".join(entry.items)), subtitle, _status(entry), tuple(details),
                     reinstallable=removed and not blocked_reason(entry))
