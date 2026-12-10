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


class RemovalMode(enum.Enum):
    """Either keep system configuration or remove it too (GLOSSARY.md: Removal Mode)."""

    REMOVE = "Remove"
    REMOVE_COMPLETELY = "Remove completely"


@dataclass(frozen=True)
class Simulation:
    """What a Source's own resolver says a Removal would do. Nothing was changed.

    Source-neutral: every backend answers in these terms.
    orphaned_dependencies: removed along with the item (Unused Packages that were
        already there are not included).
    kept_dependencies: orphans the caller asked to keep; they stay, marked
        Explicitly Installed.
    dependent_items: other Installed Items that would be removed because they need the item.
    """

    orphaned_dependencies: tuple[InstalledItem, ...] = ()
    kept_dependencies: tuple[InstalledItem, ...] = ()
    dependent_items: tuple[InstalledItem, ...] = ()
    space_freed: int = 0  # bytes


@dataclass(frozen=True)
class Preview:
    """The simulated result of a Removal, shown before anything changes."""

    item: InstalledItem
    mode: RemovalMode
    orphaned_dependencies: tuple[InstalledItem, ...]
    kept_dependencies: tuple[InstalledItem, ...]
    dependent_items: tuple[InstalledItem, ...]
    space_freed: int

    @property
    def mark_explicit(self) -> tuple[str, ...]:
        """The plan's "mark Explicitly Installed" actions: the unticked dependencies."""
        return tuple(sorted(i.name for i in self.kept_dependencies))

    @property
    def total_count(self) -> int:
        """Everything the confirm button names: the item, its orphans and its dependents."""
        return 1 + len(self.orphaned_dependencies) + len(self.dependent_items)
