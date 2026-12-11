"""The text of one inventory row, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass

from gi.repository import GLib

from karmel.core.model import InstalledItem, Source
from karmel.core.trust import TrustLevel, rate
from karmel.i18n import _

TRUST_NOTE = _(
    "Trust ratings are a heuristic based on where software came from and whether it "
    "is intact. They are not a malware scan. Ratings are worked out on this computer "
    "and your software list is never sent anywhere."
)


def trust_label(level: TrustLevel) -> str:
    return {
        TrustLevel.TRUSTED: _("Trusted"),
        TrustLevel.LIKELY_SAFE: _("Likely safe"),
        TrustLevel.UNVERIFIED: _("Unverified"),
        TrustLevel.RISKY: _("Risky"),
    }[level]


@dataclass(frozen=True)
class RowText:
    title: str
    subtitle: str
    size: str
    trust: str


@dataclass(frozen=True)
class DetailsText:
    title: str
    rating: str
    evidence: tuple[str, ...]


def describe(item: InstalledItem) -> RowText:
    how = _("Explicitly installed") if item.explicitly_installed else _("Installed as a dependency")
    parts = [item.version, item.source.label]
    if item.flatpak:
        parts.append(_("User installation") if item.flatpak.per_user else _("System installation"))
    return RowText(
        title=item.name,
        subtitle=" · ".join((*parts, how)),
        size=GLib.format_size(item.installed_size),
        trust=trust_label(rate(item).level),
    )


def details(item: InstalledItem) -> DetailsText:
    rating = rate(item)
    return DetailsText(
        title=item.name,
        rating=trust_label(rating.level),
        evidence=tuple(e.text for e in rating.evidence),
    )


def unavailable_notice(unavailable: list[Source]) -> str:
    """The banner text for Sources missing from this machine; empty if none are."""
    if not unavailable:
        return ""
    names = ", ".join(s.label for s in unavailable)
    template = _("{sources} is unavailable") if len(unavailable) == 1 else _("{sources} are unavailable")
    return template.format(sources=names)
