"""Protected Items: a table of rules plus a small evaluator, shared by every Source.

Each rule says "an item matching this must never be removed, because of this
reason". The table sits next to the trust rules (trust.py) and works the same
way: add a rule here and nothing else changes. Later Preview tickets (Cleanup
Steps, Repair, every Source) reuse check() on their own removal sets.

Rules see an InstalledItem plus MachineFacts, the few things about *this*
machine that decide protection (running kernel, active desktop and so on).
Reading those facts off the real machine is machine_facts.py's job, so the
core stays free of I/O.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from karmel.core.model import InstalledItem, ProtectedHit, Source
from karmel.i18n import _


@dataclass(frozen=True)
class MachineFacts:
    """What is active on this machine; package names are APT package names.

    Empty means nothing of that kind is known, so nothing is protected for it.
    """

    kernel_release: str = ""  # uname -r, e.g. "6.8.0-31-generic"
    display_manager: frozenset[str] = frozenset()
    desktop_session: frozenset[str] = frozenset()
    network_stack: frozenset[str] = frozenset()
    snaps_installed: bool = False


@dataclass(frozen=True)
class ProtectedRule:
    applies: Callable[[InstalledItem, MachineFacts], bool]
    reason: str


# -- names, as data -----------------------------------------------------------

# ponytail: every bootloader package counts, active or not; the cost is that an
# unused second bootloader cannot be removed here. Detect the active one if that bites.
BOOTLOADER_PACKAGES = frozenset({
    "grub-common", "grub2-common", "grub-pc", "grub-pc-bin", "grub-efi",
    "grub-efi-amd64", "grub-efi-amd64-bin", "grub-efi-amd64-signed",
    "grub-efi-arm64", "grub-efi-arm64-bin", "grub-efi-arm64-signed",
    "shim", "shim-signed", "systemd-boot", "systemd-boot-efi",
})
KERNEL_PACKAGE_PREFIXES = (
    "linux-image-", "linux-image-unsigned-", "linux-modules-", "linux-modules-extra-",
)
POLKIT_PACKAGES = frozenset({"polkitd", "policykit-1", "pkexec"})
SUDO_PACKAGES = frozenset({"sudo", "sudo-rs"})
PACKAGE_MANAGER_PACKAGES = frozenset({"apt", "dpkg"})
SNAP_SYSTEM_TYPES = frozenset({"snapd", "os", "base"})  # snapd itself, core, core22 ...
KARMEL_NAMES = frozenset({"karmel", "io.github.basemnassar11.Karmel"})  # deb, Flatpak


def _apt_named(item: InstalledItem, names: Iterable[str]) -> bool:
    return item.source is Source.APT and item.name in names


def _running_kernel(item: InstalledItem, machine: MachineFacts) -> bool:
    return bool(machine.kernel_release) and _apt_named(
        item, {p + machine.kernel_release for p in KERNEL_PACKAGE_PREFIXES})


# -- the rules ----------------------------------------------------------------

RULES: tuple[ProtectedRule, ...] = (
    ProtectedRule(lambda i, m: i.apt_essential,
                  _("Ubuntu marks it as essential: the system cannot run without it.")),
    ProtectedRule(lambda i, m: i.apt_priority in ("required", "important"),
                  _("It is part of the base system that every Ubuntu install needs.")),
    ProtectedRule(_running_kernel,
                  _("It is the running kernel, which the computer is using right now.")),
    ProtectedRule(lambda i, m: _apt_named(i, BOOTLOADER_PACKAGES),
                  _("It is the bootloader, which the computer needs to start.")),
    ProtectedRule(lambda i, m: _apt_named(i, m.display_manager),
                  _("It is the login screen this computer uses.")),
    ProtectedRule(lambda i, m: _apt_named(i, m.desktop_session),
                  _("It is part of the desktop you are using.")),
    ProtectedRule(lambda i, m: _apt_named(i, m.network_stack),
                  _("It manages this computer's network connection.")),
    ProtectedRule(lambda i, m: _apt_named(i, POLKIT_PACKAGES),
                  _("It is how administrator approval works, which removing software needs.")),
    ProtectedRule(lambda i, m: _apt_named(i, SUDO_PACKAGES),
                  _("It lets administrators run commands, which the system needs to be managed.")),
    ProtectedRule(lambda i, m: _apt_named(i, PACKAGE_MANAGER_PACKAGES),
                  _("It is the package manager that installs and removes software.")),
    ProtectedRule(lambda i, m: _apt_named(i, {"snapd"}) and m.snaps_installed,
                  _("Snap apps are installed here, and they cannot run without it.")),
    ProtectedRule(lambda i, m: i.source is Source.SNAP and i.snap is not None
                  and i.snap.snap_type in SNAP_SYSTEM_TYPES,
                  _("Snap apps cannot run without it.")),
    ProtectedRule(lambda i, m: i.name in KARMEL_NAMES,
                  _("It is this app, which cannot remove itself.")),
)


def check(items: Iterable[InstalledItem], machine: MachineFacts) -> tuple[ProtectedHit, ...]:
    """Every Protected Item in a removal set, each with the reason of every rule that fired."""
    hits = []
    for item in items:
        reasons = tuple(r.reason for r in RULES if r.applies(item, machine))
        if reasons:
            hits.append(ProtectedHit(item, reasons))
    return tuple(hits)
