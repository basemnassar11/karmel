"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import InstalledItem, Source


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, is an AppImage, or is a deb the
    user installed explicitly after the OS install. Everything else is a
    System Component.

    ponytail: Flatpak apps join when their backend lands.
    """
    return (
        item.source is Source.APPIMAGE
        or item.has_visible_launcher
        or (
            item.source is Source.APT
            and item.explicitly_installed
            and not item.in_os_install
        )
    )
