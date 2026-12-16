"""Domain types shared by the backends, the core and the UI (see GLOSSARY.md)."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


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

    @property
    def wire(self) -> str:
        """The name the plan and the History use for it: "apt", "snap", "flatpak", "appimage", "manual"."""
        return self.name.lower()

    @classmethod
    def from_wire(cls, text: str) -> Source:
        return cls[text.upper()]


# An AppImage or Manual Install is files, not packages.
FILE_SOURCES = (Source.APPIMAGE, Source.MANUAL)


class TrustRating(enum.Enum):
    """How far an item can be trusted, worst last. Computed by the trust engine."""

    TRUSTED = "Trusted"
    LIKELY_SAFE = "Likely safe"
    UNVERIFIED = "Unverified"
    RISKY = "Risky"

    @property
    def label(self) -> str:
        return self.value

    @property
    def wire(self) -> str:
        """The name the plan and the History use for it: "apt", "snap", "flatpak", "appimage", "manual"."""
        return self.name.lower()

    @classmethod
    def from_wire(cls, text: str) -> Source:
        return cls[text.upper()]


# An AppImage or Manual Install is files, not packages.
FILE_SOURCES = (Source.APPIMAGE, Source.MANUAL)


@dataclass(frozen=True)
class ItemIdentity:
    """The stable identity of an Installed Item across selection, plans and the fingerprint."""

    source: Source
    key: str  # the Flatpak ref, the file path, or the item's name
    per_user: bool = False  # Flatpak only: the user installation, as opposed to the system one

    @property
    def target(self) -> tuple[str, str, bool]:
        """The (source, key, per_user) triple the plan's targets carry."""
        return (self.source.wire, self.key, self.per_user)


@dataclass(frozen=True)
class AptRepo:
    """One configured repository that offers an installed deb's exact version."""

    origin: str  # the Release file's Origin, e.g. "Ubuntu", "UbuntuESMApps", "LP-PPA-owner-name"
    archive: str  # suite, e.g. "noble-security"
    component: str  # e.g. "main", "universe"
    site: str  # host name, e.g. "ppa.launchpadcontent.net"
    signed: bool  # apt verified the repository's signature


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
    from_bundle: bool = False  # its remote has no URL: installed from a .flatpak bundle file
    commit: str = ""  # the deployed OSTree commit, which tells two builds of one ref apart
    runtime_end_of_life: str | None = None  # the same for the runtime an app runs on: no more security updates

    @property
    def installation_label(self) -> str:
        return "user" if self.per_user else "system"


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
class FileFacts:
    """Facts about the file or directory behind an AppImage or Manual Install,
    for the trust rules. setuid/setgid are only recorded for regular files."""

    path: str
    owner: str
    world_writable: bool = False
    setuid: bool = False
    setgid: bool = False


@dataclass(frozen=True)
class ShippedPrivileges:
    """Privileged parts an item ships, as absolute paths on the machine, for any Source.

    setuid_files: regular files with the setuid or setgid bit.
    root_services: system services (systemd units) that run as root.
    autostart_entries: .desktop files that start something at login.
    """

    setuid_files: tuple[str, ...] = ()
    root_services: tuple[str, ...] = ()
    autostart_entries: tuple[str, ...] = ()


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
    display_name: str = ""  # human-readable name; "" falls back to name
    installed_date: datetime | None = None  # "Installed or updated"; timezone-aware
    icon: str = ""  # themed icon name or absolute file path; "" when unknown
    revision: str = ""
    channel: str = ""
    snap: SnapFacts | None = None  # set for Snap items only
    trust_rating: TrustRating | None = None  # None until the trust engine rates the item
    checksums: ChecksumCheck | None = None  # APT only; None when not verified or not applicable
    file_facts: FileFacts | None = None  # AppImage and Manual Install only
    flatpak: FlatpakFacts | None = None  # set for Flatpak items only
    privileges: ShippedPrivileges = field(default_factory=ShippedPrivileges)
    # APT facts for the Protected Item rules.
    apt_essential: bool = False  # dpkg's Essential field
    apt_priority: str = ""  # required, important, standard, optional, extra
    # Names its user data may carry besides the item's own name (Leftover User Data).
    launcher_ids: tuple[str, ...] = ()  # .desktop file names without ".desktop"
    wm_classes: tuple[str, ...] = ()  # StartupWMClass values

    @property
    def display_label(self) -> str:
        """The name shown to the user: the AppStream Details name, or name when absent."""
        return self.display_name or self.name


def item_identity(item: InstalledItem) -> ItemIdentity:
    """One identity for an Installed Item: its Source, its Source's own key, and its installation."""
    if item.flatpak:
        return ItemIdentity(item.source, item.flatpak.ref, item.flatpak.per_user)
    if item.file_facts:
        return ItemIdentity(item.source, item.file_facts.path)
    return ItemIdentity(item.source, item.name)


def item_data_names(item: InstalledItem) -> set[str]:
    """The names the item's Leftover User Data may carry: its own, its launchers and window classes."""
    return {item.name, *item.launcher_ids, *item.wm_classes}


class RemovalMode(enum.Enum):
    """Either keep system configuration or remove it too (GLOSSARY.md: Removal Mode)."""

    REMOVE = "Remove"
    REMOVE_COMPLETELY = "Remove completely"


@dataclass(frozen=True)
class FileRemoval:
    """One file or directory a Removal would take. Nothing here deletes it."""

    path: Path
    size: int  # bytes; a directory counts everything inside it
    to_trash: bool  # in the user's home: moved to the Trash, not deleted


@dataclass(frozen=True)
class CleanupEntry:
    """One thing a Cleanup Step would remove: a package name, a file name or a snap."""

    name: str
    size: int  # bytes
    detail: str = ""  # what tells entries of one name apart, e.g. "Revision 9303"
    revision: str = ""  # a snap revision, for the helper (detail is translated text)
    left_behind: LeftBehindEntry | None = None  # the Left-behind Entry itself, for the helper


@dataclass(frozen=True)
class Simulation:
    """What a Source's own resolver says a Removal would do. Nothing was changed.

    Source-neutral: every backend answers in these terms.
    orphaned_dependencies: removed along with the item (Unused Packages that were
        already there are not included).
    kept_dependencies: orphans the caller asked to keep; they stay, marked
        Explicitly Installed.
    dependent_items: other Installed Items that would be removed because they need the item.
    used_by: names of other installed items that still use this one (a Flatpak runtime an app runs on,
        a snap's shared content); the Removal is refused while any exist.
    """

    orphaned_dependencies: tuple[InstalledItem, ...] = ()
    kept_dependencies: tuple[InstalledItem, ...] = ()
    dependent_items: tuple[InstalledItem, ...] = ()
    space_freed: int = 0  # bytes
    # File-based Sources (AppImage, Manual Install) only; see FileRemoval.
    files: tuple[FileRemoval, ...] = ()  # the item itself
    cleanup_files: tuple[FileRemoval, ...] = ()  # its launcher, autostart entry and icons
    refresh_caches: bool = False  # refresh the desktop and icon caches afterwards
    cannot_remove: str = ""  # why the item is listed but never removed; "" when it can be
    used_by: tuple[str, ...] = ()
    # APT's Cleanup Step candidates, as they stand once this Removal has happened.
    unused_packages: tuple[InstalledItem, ...] = ()  # autoremovable before this Operation
    leftover_config: tuple[InstalledItem, ...] = ()  # in dpkg's "rc" state before this Operation
    cached_files: tuple[CleanupEntry, ...] = ()  # downloaded package files
    # Flatpak's Cleanup Step candidate: runtimes and extensions no app uses once the item is gone.
    unused_refs: tuple[InstalledItem, ...] = ()
    # Snap's Cleanup Step candidate: disabled revisions of snaps other than the item.
    old_revisions: tuple[CleanupEntry, ...] = ()


@dataclass(frozen=True)
class ProtectedHit:
    """A Protected Item in a removal set, with a plain-language reason for each rule that fired."""

    item: InstalledItem
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class LeftoverEntry:
    """A folder of Leftover User Data offered in the Preview. Nothing here deletes it."""

    path: Path
    size: int  # bytes
    ticked: bool  # pre-ticked: only under "Remove completely"


class LeftBehindKind(enum.Enum):
    SYSTEMD_LINK = "Service link"
    AUTOSTART = "Autostart entry"
    MIME_ASSOCIATION = "File association"


@dataclass(frozen=True)
class LeftBehindEntry:
    """A Left-behind Entry: dangling, not owned by any package, never a mask.

    path: the link, autostart file or mimeapps.list that holds it.
    detail: for a file association, "<mime type>: <missing launcher id>"; else "".
    """

    kind: LeftBehindKind
    path: Path
    detail: str = ""


class CleanupKind(enum.Enum):
    """The Cleanup Steps, in the order the Preview lists them."""

    UNUSED_PACKAGES = "Unused Packages"
    LEFTOVER_CONFIG = "Leftover configuration"
    PACKAGE_CACHE = "Package cache"
    LAUNCHERS_AND_ICONS = "Launchers and icons"  # AppImage and Manual Install
    UNUSED_RUNTIMES = "Unused runtimes"  # Flatpak
    OLD_SNAP_REVISIONS = "Old versions of other snaps"
    LEFT_BEHIND = "Left-behind Entries"  # any Source


@dataclass(frozen=True)
class CleanupStep:
    """One Cleanup Step in the Preview, with its own checkbox.

    protected_hits: Protected Items the step would take; any hit skips the step
    (the rest of the Operation still runs).
    """

    kind: CleanupKind
    entries: tuple[CleanupEntry, ...]
    protected_hits: tuple[ProtectedHit, ...] = ()

    @property
    def skipped(self) -> bool:
        return bool(self.protected_hits)

    @property
    def ticked(self) -> bool:
        """Ticked by default, unless the step is skipped."""
        return not self.skipped

    @property
    def size(self) -> int:
        return sum(e.size for e in self.entries)


@dataclass(frozen=True)
class Preview:
    """The simulated result of a Removal, shown before anything changes.

    protected_hits: Protected Items the Removal would take; any hit refuses it.
    used_by: names of other installed items that still use this one; any of them refuses it.
    warnings: plain-language cautions the user reads before confirming.
    """

    item: InstalledItem
    mode: RemovalMode
    orphaned_dependencies: tuple[InstalledItem, ...]
    kept_dependencies: tuple[InstalledItem, ...]
    dependent_items: tuple[InstalledItem, ...]
    space_freed: int
    items: tuple[InstalledItem, ...] = ()
    protected_hits: tuple[ProtectedHit, ...] = ()
    warnings: tuple[str, ...] = ()
    leftover_user_data: tuple[LeftoverEntry, ...] = ()
    files: tuple[FileRemoval, ...] = ()
    cleanup_files: tuple[FileRemoval, ...] = ()
    refresh_caches: bool = False
    cannot_remove: str = ""
    cannot_remove_items: tuple[tuple[str, str], ...] = ()
    used_by: tuple[str, ...] = ()
    used_by_items: tuple[tuple[str, tuple[str, ...]], ...] = ()
    cleanup_steps: tuple[CleanupStep, ...] = ()
    fingerprint: str = ""  # the opaque digest of the Removal Facts this Preview was projected from

    @property
    def selected_items(self) -> tuple[InstalledItem, ...]:
        """All Installed Items chosen for Removal (one or more)."""
        return self.items or (self.item,)

    @property
    def refused(self) -> bool:
        return bool(
            self.protected_hits or self.used_by or self.used_by_items
            or self.cannot_remove or self.cannot_remove_items
        )

    @property
    def mark_explicit(self) -> tuple[str, ...]:
        """The plan's "mark Explicitly Installed" actions: the unticked dependencies."""
        return tuple(sorted(i.name for i in self.kept_dependencies))

    @property
    def trashed_size(self) -> int:
        """Bytes that go to the Trash: not in space_freed, since the Trash still holds them."""
        return sum(f.size for f in (*self.files, *self.cleanup_files) if f.to_trash)

    @property
    def total_count(self) -> int:
        """Everything the confirm button names: the items, their orphans and their dependents."""
        return len(self.selected_items) + len(self.orphaned_dependencies) + len(self.dependent_items)
