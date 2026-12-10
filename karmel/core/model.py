"""Domain types shared by the backends, the core and the UI (see GLOSSARY.md)."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime


class Source(enum.Enum):
    """One way software gets onto the machine."""

    APT = "APT"
    SNAP = "Snap"
    FLATPAK = "Flatpak"
    APPIMAGE = "AppImage"
    MANUAL = "Manual Install"

    @property
    def label(self) -> str:
        return self.value


class TrustRating(enum.Enum):
    """How far an item can be trusted, worst last. Computed by the trust engine."""

    TRUSTED = "Trusted"
    LIKELY_SAFE = "Likely safe"
    UNVERIFIED = "Unverified"
    RISKY = "Risky"

    @property
    def label(self) -> str:
        return self.value


@dataclass(frozen=True)
class InstalledItem:
    """One unit installed by exactly one Source, with the facts backends report."""

    name: str
    version: str
    source: Source
    installed_size: int  # bytes
    explicitly_installed: bool
    # Facts for Application classification; the core decides what they mean.
    has_visible_launcher: bool = False
    in_os_install: bool = False  # present in the installer's initial package status
    # Details-pane facts.
    description: str = ""
    icon: str | None = None  # themed icon name, or an absolute file path
    installed_or_updated: datetime | None = None  # timezone-aware; None when the Source can't say
    trust_rating: TrustRating | None = None  # None until the trust engine rates the item
