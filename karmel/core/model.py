"""Domain types shared by the backends, the core and the UI (see GLOSSARY.md)."""

from __future__ import annotations

import enum
from dataclasses import dataclass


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


@dataclass(frozen=True)
class AptRepo:
    """One configured repository that offers an installed deb's exact version."""

    origin: str  # the Release file's Origin, e.g. "Ubuntu", "UbuntuESMApps", "LP-PPA-owner-name"
    archive: str  # suite, e.g. "noble-security"
    component: str  # e.g. "main", "universe"
    site: str  # host name, e.g. "ppa.launchpadcontent.net"
    signed: bool  # apt verified the repository's signature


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
