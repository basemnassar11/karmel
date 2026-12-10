"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import FlatpakKind, InstalledItem, Source


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, is a Flatpak app, is an AppImage, or is a
    deb the user installed explicitly after the OS install. Everything else (including
    Flatpak runtimes and extensions) is a System Component.
    """
    if item.flatpak:
        return item.flatpak.kind is FlatpakKind.APP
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
