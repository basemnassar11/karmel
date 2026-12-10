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
class AptRepo:
    """One configured repository that offers an installed deb's exact version."""

    origin: str  # the Release file's Origin, e.g. "Ubuntu", "UbuntuESMApps", "LP-PPA-owner-name"
    archive: str  # suite, e.g. "noble-security"
    component: str  # e.g. "main", "universe"
    site: str  # host name, e.g. "ppa.launchpadcontent.net"
    signed: bool  # apt verified the repository's signature


@dataclass(frozen=True)
class ChecksumCheck:
    """Where verifying an APT item's installed files against its package checksums stands."""

    done: bool = True
    checked: int = 0  # files compared (configuration files and unreadable files excluded)
    failed: tuple[str, ...] = ()  # absolute paths whose content differs from the package's
    unreadable: tuple[str, ...] = ()  # files the user may not read: noted, never a failure


CHECKING = ChecksumCheck(done=False)


@dataclass(frozen=True)
class SnapFacts:
    """What snapd reports that later Trust rules need (empty strings mean unknown)."""

    snap_type: str  # app, base, os, snapd, kernel, gadget
    base: str
    confinement: str  # strict, classic, devmode
    devmode: bool
    publisher_validation: str  # verified, starred, unproven; "" without a publisher
    store_signed: bool  # False for side-loaded snaps (no snap-id or publisher)
    connected_interfaces: tuple[str, ...]  # interfaces this snap's plugs are connected on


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
    # Provenance facts for Trust (APT only): the repositories offering this exact
    # version. Empty means a local .deb or a repository that was removed.
    apt_repos: tuple[AptRepo, ...] = ()
    # Shown in the list when the Source knows them.
    description: str = ""
    installed_date: datetime | None = None  # "Installed or updated"; timezone-aware
    icon: str = ""  # themed icon name or absolute file path; "" when unknown
    revision: str = ""
    channel: str = ""
    snap: SnapFacts | None = None  # set for Snap items only
    trust_rating: TrustRating | None = None  # None until the trust engine rates the item
    checksums: ChecksumCheck | None = None  # APT only; None when not verified or not applicable
