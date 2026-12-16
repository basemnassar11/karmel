"""The words of the History screen, kept free of widgets so they can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from karmel.core.model import Source
from karmel.core.reinstall import FILE_SOURCES, blocked_reason, display_name, entry_for_item
from karmel.history import HistoryEntry, HistoryStep
from karmel.i18n import _
from karmel.ui.operation_text import freed_text, step_name
from karmel.ui.row_text import format_size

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
        return f"{step_name(step.name)}: {outcome}. {step.reason}"
    outcome = _("done") if step.outcome == "done" else _("failed")
    line = f"{step_name(step.name)}: {outcome}"
    if step.space_freed > 0:
        line += ", " + _("{size} freed").format(size=format_size(step.space_freed))
    elif step.space_freed < 0:
        line += ", " + freed_text(step.space_freed)
    if step.home_folder:
        line += " " + _("(in {folder})").format(folder=step.home_folder)
    return line


def _format_when(entry: HistoryEntry) -> str:
    try:
        return entry.time.astimezone().strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return entry.time.strftime("%Y-%m-%d %H:%M")


def _items_label(entry: HistoryEntry) -> str:
    if not entry.items:
        return _("Unknown item")
    if len(entry.items) == 1 and entry.source != "multi":
        return display_name(entry)
    return ", ".join(display_name(entry_for_item(entry, raw)) for raw in entry.items)


def describe_entry(entry: HistoryEntry) -> EntryText:
    when = _format_when(entry)
    subtitle = _("{when} · {user}").format(when=when, user=entry.user.name)
    if entry.space_freed > 0:
        subtitle += " · " + _("{size} freed").format(size=format_size(entry.space_freed))
    details = []
    if entry.orphaned_dependencies:
        details.append(_("Removed along with it: {names}").format(
            names=", ".join(entry.orphaned_dependencies)))
    details.extend(_step_line(s) for s in entry.steps)
    removed = entry.kind == "remove" and entry.status == "done"
    if removed and entry.source in FILE_SOURCES:  # an AppImage or Manual Install says it cannot come back
        details.append(blocked_reason(entry))
    items_label = _items_label(entry)
    return EntryText(_kind_title(entry.kind, items_label), subtitle, _status(entry), tuple(details),
                     reinstallable=removed and not blocked_reason(entry))


@dataclass(frozen=True)
class EntryItemText:
    item: str
    label: str
    source_label: str
    reinstallable: bool
    blocked_reason: str


def describe_entry_items(entry: HistoryEntry) -> tuple[EntryItemText, ...]:
    """Per-item Reinstall rows for an expanded finished multi-item Removal record."""
    if entry.kind != "remove" or entry.status != "done" or len(entry.items) <= 1:
        return ()
    rows: list[EntryItemText] = []
    for raw_item in entry.items:
        scoped = entry_for_item(entry, raw_item)
        src_label = Source.from_wire(scoped.source).label if scoped.source in {s.wire for s in Source} else _("Unknown")
        reason = blocked_reason(entry, raw_item)
        rows.append(EntryItemText(
            item=raw_item,
            label=display_name(scoped),
            source_label=src_label,
            reinstallable=not reason,
            blocked_reason=reason,
        ))
    return tuple(rows)
