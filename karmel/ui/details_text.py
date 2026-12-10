"""The text of the details pane and sort menu, kept free of widgets so it can be tested."""

from __future__ import annotations

from gi.repository import GLib

from karmel.core.browse import SortKey
from karmel.core.model import InstalledItem
from karmel.i18n import _
from karmel.ui.row_text import details as trust_details


def date_label() -> str:
    # One label for every Source: some only record the last update.
    return _("Installed or updated")


def sort_label(key: SortKey) -> str:
    return {SortKey.NAME: _("Name"), SortKey.SIZE: _("Size"), SortKey.DATE: date_label()}[key]


def details(item: InstalledItem) -> list[tuple[str, str]]:
    """(label, value) rows for the details pane; the icon is drawn separately."""
    when = item.installed_date
    date = (
        GLib.DateTime.new_from_unix_local(int(when.timestamp())).format("%-d %b %Y")
        if when else _("Unknown")
    )
    trust = trust_details(item)
    return [
        (_("Name"), item.name),
        (_("Version"), item.version),
        (_("Source"), item.source.label),
        (_("Size"), GLib.format_size(item.installed_size)),
        (date_label(), date),
        (_("Description"), item.description or _("No description")),
        (_("Trust Rating"), trust.rating),
        (_("Evidence"), "\n".join(f"• {line}" for line in trust.evidence)),
        (_("Explicitly installed"),
         _("Yes") if item.explicitly_installed else _("No, installed as a dependency")),
    ]
