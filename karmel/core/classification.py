"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import FlatpakKind, InstalledItem


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, is a Flatpak app, or is a deb the
    user installed explicitly after the OS install. Everything else (including
    Flatpak runtimes and extensions) is a System Component.

    ponytail: AppImages join when their backend lands.
    """
    if item.flatpak:
        return item.flatpak.kind is FlatpakKind.APP
    return item.has_visible_launcher or (
        item.explicitly_installed and not item.in_os_install
    )
