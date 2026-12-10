"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import FlatpakKind, InstalledItem, Source


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, is a Flatpak app, or is a deb the
    user installed explicitly after the OS install. Everything else (including
    Flatpak runtimes and extensions) is a System Component.

    ponytail: AppImages join when their backend lands.
    """
    if item.flatpak:
        return item.flatpak.kind is FlatpakKind.APP
    if item.source is Source.SNAP:
        # ponytail: a snap is an Application only with a launcher, so bases, core,
        # snapd, content snaps and launcher-less CLI snaps stay System Components.
        return item.has_visible_launcher
    return item.has_visible_launcher or (
        item.explicitly_installed and not item.in_os_install
    )
