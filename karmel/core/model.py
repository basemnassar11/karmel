"""Domain types shared by the backends, the core and the UI (see GLOSSARY.md)."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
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


class FlatpakKind(enum.Enum):
    APP = "app"
    RUNTIME = "runtime"
    EXTENSION = "extension"  # a runtime that declares ExtensionOf


@dataclass(frozen=True)
class FlatpakPermissions:
    """The sandbox permissions from a Flatpak's own metadata (overrides not applied)."""

    shared: tuple[str, ...] = ()
    sockets: tuple[str, ...] = ()
    devices: tuple[str, ...] = ()
    filesystems: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    session_bus: tuple[tuple[str, str], ...] = ()  # (bus name, policy)
    system_bus: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class FlatpakFacts:
    """What libflatpak reports about one Flatpak; later Trust rules read these."""

    ref: str  # e.g. app/org.gnome.Calculator/x86_64/stable
    kind: FlatpakKind
    per_user: bool  # user installation, as opposed to the system one
    origin: str  # remote name the ref came from
    origin_url: str | None = None
    remote_gpg_verify: bool | None = None  # None: the remote is gone, so unknown
    permissions: FlatpakPermissions = field(default_factory=FlatpakPermissions)
    end_of_life: str | None = None  # reason (or the ref that replaces it)
    flathub_verified: bool | None = None  # None: local metadata cannot tell

    @property
    def installation_label(self) -> str:
        return "user" if self.per_user else "system"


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
    # Shown in the list when the Source knows them.
    description: str = ""
    installed_date: datetime | None = None  # "Installed or updated"
    icon: str = ""
    revision: str = ""
    channel: str = ""
    snap: SnapFacts | None = None  # set for Snap items only
    flatpak: FlatpakFacts | None = None  # set for Flatpak items only
