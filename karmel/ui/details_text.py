"""The text of the details pane and sort menu, kept free of widgets so it can be tested."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gi.repository import GLib

from karmel.core.browse import SortKey
from karmel.core.model import InstalledItem, Source
from karmel.core.protected import MachineFacts, check as check_protected
from karmel.i18n import _
from karmel.ui.row_text import details as trust_details, format_size, short_path


@dataclass(frozen=True)
class SelectionSummary:
    title: str
    subtitle: str
    by_source: tuple[tuple[str, str], ...]


def selection_summary(items: Sequence[InstalledItem]) -> SelectionSummary:
    """Summary text for the Details pane when Selection Mode is active."""
    n = len(items)
    if n == 0:
        title = _("No items selected")
    elif n == 1:
        title = _("1 item selected")
    else:
        title = _("{n} items selected").format(n=n)
    total = sum(max(i.installed_size, 0) for i in items)
    subtitle = _("{size} total").format(size=format_size(total))
    counts: dict[Source, int] = {}
    for item in items:
        counts[item.source] = counts.get(item.source, 0) + 1
    by_source = tuple(
        (src.label, _("1 item") if counts[src] == 1 else _("{n} items").format(n=counts[src]))
        for src in Source if src in counts
    )
    return SelectionSummary(title, subtitle, by_source)


def date_label() -> str:
    # One label for every Source: some only record the last update.
    return _("Installed or updated")


def sort_label(key: SortKey) -> str:
    return {SortKey.NAME: _("Name"), SortKey.SIZE: _("Size"), SortKey.DATE: date_label()}[key]


def _format_date(item: InstalledItem) -> str:
    when = item.installed_date
    if not when:
        return _("Unknown")
    try:
        dt = GLib.DateTime.new_from_unix_local(int(when.timestamp()))
    except (OSError, OverflowError, ValueError):
        dt = None
    formatted = dt.format("%-d %b %Y") if dt is not None else None
    return formatted or _("Unknown")


def _source_detail(item: InstalledItem) -> str:
    if item.flatpak:
        scope = _("User installation") if item.flatpak.per_user else _("System installation")
        origin = f", {item.flatpak.origin}" if item.flatpak.origin else ""
        return f"{item.source.label} ({scope}{origin})"
    if item.snap and item.snap.confinement:
        return f"{item.source.label} ({item.snap.confinement})"
    return item.source.label


def overview_facts(item: InstalledItem, home: Path | None = None) -> list[tuple[str, str]]:
    """Compact (label, value) rows for the Details pane's Overview group."""
    how = _("Explicitly installed") if item.explicitly_installed else _("Installed as a dependency")
    facts = [
        (_("Source"), f"{_source_detail(item)} · {how}"),
        (_("Version"), item.version or _("Not versioned")),
    ]
    if item.file_facts:
        facts.append((_("Location"), short_path(item.file_facts.path, home)))
    if item.flatpak:
        facts.append((_("Reference"), item.flatpak.ref))
    facts.append((date_label(), _format_date(item)))
    if item.description:
        facts.append((_("Description"), item.description))
    return facts


def protected_reasons(item: InstalledItem, machine: MachineFacts) -> tuple[str, ...]:
    """Plain-language reasons this item itself is a Protected Item, in rule order."""
    hits = check_protected((item,), machine)
    return hits[0].reasons if hits else ()


def details(item: InstalledItem) -> list[tuple[str, str]]:
    """(label, value) rows for the details pane; the icon is drawn separately."""
    trust = trust_details(item)
    rows = [
        (_("Name"), item.display_label),
        (_("Version"), item.version or _("Not versioned")),
        (_("Source"), item.source.label),
    ]
    if item.file_facts:
        rows.append((_("Location"), item.file_facts.path))
    rows.extend([
        (_("Size"), format_size(item.installed_size)),
        (date_label(), _format_date(item)),
        (_("Description"), item.description or _("No description")),
        (_("Trust Rating"), trust.rating),
        (_("Evidence"), "\n".join(f"• {line}" for line in trust.evidence)),
        (_("Explicitly installed"),
         _("Yes") if item.explicitly_installed else _("No, installed as a dependency")),
    ])
    return rows
