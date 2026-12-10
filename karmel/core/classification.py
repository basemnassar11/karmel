"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import InstalledItem, Source


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, is an AppImage, or is a deb the
    user installed explicitly after the OS install. Everything else is a
    System Component.

    ponytail: Flatpak apps join when their backend lands.
    """
    if item.source is Source.SNAP:
        # ponytail: a snap is an Application only with a launcher, so bases, core,
        # snapd, content snaps and launcher-less CLI snaps stay System Components.
        return item.has_visible_launcher
    if item.source is Source.APPIMAGE:
        return True
    return item.has_visible_launcher or (
        item.source is Source.APT
        and item.explicitly_installed
        and not item.in_os_install
    )
