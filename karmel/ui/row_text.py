"""The text of one inventory row, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import InstalledItem, Source
from karmel.i18n import _


@dataclass(frozen=True)
class RowText:
    title: str
    subtitle: str
    size: str


def describe(item: InstalledItem) -> RowText:
    how = _("Explicitly installed") if item.explicitly_installed else _("Installed as a dependency")
    parts = [item.version, item.source.label]
    if item.flatpak:
        parts.append(_("User installation") if item.flatpak.per_user else _("System installation"))
    return RowText(
        title=item.name,
        subtitle=" · ".join((*parts, how)),
        size=GLib.format_size(item.installed_size),
    )


def unavailable_notice(unavailable: list[Source]) -> str:
    """The banner text for Sources missing from this machine; empty if none are."""
    if not unavailable:
        return ""
    names = ", ".join(s.label for s in unavailable)
    template = _("{sources} is unavailable") if len(unavailable) == 1 else _("{sources} are unavailable")
    return template.format(sources=names)
