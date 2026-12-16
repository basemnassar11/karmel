"""The text of one inventory row, kept free of widgets so it can be tested."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gi.repository import GLib

from karmel.core.model import InstalledItem, Source
from karmel.core.trust import TrustLevel, rate
from karmel.i18n import _

TRUST_NOTE = _(
    "Trust ratings are a heuristic based on where software came from and whether it "
    "is intact. They are not a malware scan. Ratings are worked out on this computer "
    "and your software list is never sent anywhere."
)


def format_size(size: int) -> str:
    """Format a byte count cleanly without overflowing GLib on negative values."""
    return GLib.format_size(max(0, size))


def trust_label(level: TrustLevel) -> str:
    return {
        TrustLevel.TRUSTED: _("Trusted"),
        TrustLevel.LIKELY_SAFE: _("Likely safe"),
        TrustLevel.UNVERIFIED: _("Unverified"),
        TrustLevel.RISKY: _("Risky"),
    }[level]


def trust_icon(level: TrustLevel) -> str:
    """Symbolic shield/status icon for a Trust Rating."""
    return {
        TrustLevel.TRUSTED: "security-high-symbolic",
        TrustLevel.LIKELY_SAFE: "security-medium-symbolic",
        TrustLevel.UNVERIFIED: "dialog-question-symbolic",
        TrustLevel.RISKY: "dialog-warning-symbolic",
    }[level]


def short_path(path: str, home: Path | None = None) -> str:
    """Shorten a path inside the user's home folder to start with ~/."""
    home_str = str(home or Path.home()).rstrip("/")
    if home_str and path.startswith(home_str + "/"):
        return "~" + path[len(home_str):]
    return path


def location_cue(item: InstalledItem, home: Path | None = None) -> str:
    """UI-layer location/kind cue for file-based Sources so pairs like /opt + .desktop read apart."""
    if not item.file_facts:
        return ""
    path = item.file_facts.path
    short = short_path(path, home)
    if item.source is Source.MANUAL and path.endswith(".desktop"):
        return _("Desktop launcher · {path}").format(path=short)
    return short


def item_fallback_icon(item: InstalledItem) -> str:
    """Icon name to show when an Installed Item has no usable themed/file icon."""
    if item.source is Source.MANUAL and item.file_facts:
        path = item.file_facts.path
        if path.endswith(".desktop"):
            return "application-x-desktop"
        if path.startswith("/opt/") or (path.startswith("/usr/local/") and "/bin/" not in path):
            return "folder"
        return "application-x-executable"
    if item.source is Source.APPIMAGE:
        return "application-x-executable"
    return "application-x-executable" if item.has_visible_launcher else "package-x-generic"


@dataclass(frozen=True)
class RowText:
    title: str
    subtitle: str
    size: str
    trust: str
    trust_level: TrustLevel = TrustLevel.UNVERIFIED


@dataclass(frozen=True)
class DetailsText:
    title: str
    rating: str
    evidence: tuple[str, ...]
    level: TrustLevel = TrustLevel.UNVERIFIED


def describe(item: InstalledItem, home: Path | None = None) -> RowText:
    how = _("Explicitly installed") if item.explicitly_installed else _("Installed as a dependency")
    parts: list[str] = []
    if item.version:
        parts.append(item.version)
    parts.append(item.source.label)
    if item.flatpak:
        parts.append(_("User installation") if item.flatpak.per_user else _("System installation"))
    if cue := location_cue(item, home):
        parts.append(cue)
    parts.append(how)
    level = rate(item).level
    return RowText(
        title=item.display_name or item.name,
        subtitle=" · ".join(parts),
        size=format_size(item.installed_size),
        trust=trust_label(level),
        trust_level=level,
    )


def details(item: InstalledItem) -> DetailsText:
    rating = rate(item)
    return DetailsText(
        title=item.display_name or item.name,
        rating=trust_label(rating.level),
        evidence=tuple(e.text for e in rating.evidence),
        level=rating.level,
    )


def count_summary(visible: int, total: int, *, show_system: bool) -> str:
    """Subtitle / count text for the main window header and status bar."""
    if total == 0:
        return _("No installed items")
    kind = _("items") if show_system else _("applications")
    if visible == total:
        return _("{total} {kind}").format(total=total, kind=kind)
    return _("{visible} of {total} {kind}").format(visible=visible, total=total, kind=kind)


def unavailable_notice(unavailable: list[Source]) -> str:
    """The banner text for Sources missing from this machine; empty if none are."""
    if not unavailable:
        return ""
    names = ", ".join(s.label for s in unavailable)
    template = _("{sources} is unavailable") if len(unavailable) == 1 else _("{sources} are unavailable")
    return template.format(sources=names)
