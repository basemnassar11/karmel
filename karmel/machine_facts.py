"""Read the MachineFacts the Protected Item rules need off the running machine.

This is the I/O the core is not allowed to do (core/protected.py only evaluates).
Every read is a plain file or directory check, so it needs no root.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from karmel.core.protected import MachineFacts

# ponytail: XDG_CURRENT_DESKTOP tokens for the desktops Ubuntu ships; an unknown
# desktop protects nothing here (its packages are still caught by Priority).
SESSION_PACKAGES = {
    "GNOME": frozenset({"ubuntu-session", "gnome-session", "gnome-session-bin", "gnome-shell"}),
    "KDE": frozenset({"plasma-desktop", "plasma-workspace", "kde-plasma-desktop"}),
    "XFCE": frozenset({"xfce4-session", "xfwm4"}),
    "LXQt": frozenset({"lxqt-session", "lxqt-core"}),
    "MATE": frozenset({"mate-session-manager", "mate-desktop-environment-core"}),
    "X-Cinnamon": frozenset({"cinnamon-session", "cinnamon"}),
    "Budgie": frozenset({"budgie-desktop", "budgie-session"}),
}
NETWORK_MANAGER = frozenset({"network-manager"})
NETWORKD = frozenset({"systemd-networkd", "netplan.io"})


def read_machine_facts(
    root: Path | str = "/",
    environ: Mapping[str, str] = os.environ,
    kernel_release: str | None = None,
) -> MachineFacts:
    """root is "/" on a real machine; tests pass a fixture tree."""
    root = Path(root)
    return MachineFacts(
        kernel_release=kernel_release if kernel_release is not None else os.uname().release,
        display_manager=_display_manager(root),
        desktop_session=_desktop_session(environ),
        network_stack=_network_stack(root),
        snaps_installed=any((root / "var/lib/snapd/snaps").glob("*.snap")),
    )


def _display_manager(root: Path) -> frozenset[str]:
    """Debian's default-display-manager names the active one's program, e.g. /usr/sbin/gdm3."""
    try:
        program = (root / "etc/X11/default-display-manager").read_text().strip()
    except OSError:
        return frozenset()
    # ponytail: assumes the program is named like its package (gdm3, lightdm, sddm).
    return frozenset({Path(program).name}) if program else frozenset()


def _desktop_session(environ: Mapping[str, str]) -> frozenset[str]:
    tokens = environ.get("XDG_CURRENT_DESKTOP", "").split(":")
    return frozenset().union(*(SESSION_PACKAGES.get(t, frozenset()) for t in tokens))


def _network_stack(root: Path) -> frozenset[str]:
    stack: frozenset[str] = frozenset()
    if (root / "run/NetworkManager").is_dir():
        stack |= NETWORK_MANAGER
    if (root / "run/systemd/netif").is_dir():
        stack |= NETWORKD
    return stack
