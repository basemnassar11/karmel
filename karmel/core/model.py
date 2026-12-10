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
class FileFacts:
    """Facts about the file or directory behind an AppImage or Manual Install,
    for the trust rules. setuid/setgid are only recorded for regular files."""

    path: str
    owner: str
    world_writable: bool = False
    setuid: bool = False
    setgid: bool = False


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
    file_facts: FileFacts | None = None  # AppImage and Manual Install only
