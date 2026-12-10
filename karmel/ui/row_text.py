"""The text of one inventory row, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import InstalledItem
from karmel.i18n import _


@dataclass(frozen=True)
class RowText:
    title: str
    subtitle: str
    size: str


def describe(item: InstalledItem) -> RowText:
    how = _("Explicitly installed") if item.explicitly_installed else _("Installed as a dependency")
    return RowText(
        title=item.name,
        subtitle=" · ".join((item.version, item.source.label, how)),
        size=GLib.format_size(item.installed_size),
    )
