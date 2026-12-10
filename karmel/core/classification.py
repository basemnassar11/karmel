"""Application vs System Component (GLOSSARY.md)."""

from __future__ import annotations

from karmel.core.model import InstalledItem


def is_application(item: InstalledItem) -> bool:
    """An Application has a visible launcher, or is a deb the user installed
    explicitly after the OS install. Everything else is a System Component.

    ponytail: only the APT rule exists; Flatpak apps and AppImages join when
    their backends land.
    """
    return item.has_visible_launcher or (
        item.explicitly_installed and not item.in_os_install
    )
