"""Trust Rating: a table of rules plus a small evaluator, shared by every Source.

Each rule says "when this holds, the item can be rated no higher than this
level, because of this Evidence". The rating is the lowest level any matching
rule allows, and every matching rule is shown to the user as Evidence.
The table is the whole policy: add a rule there, nothing else changes.

It is a heuristic about provenance and integrity, not a malware scan, and it
reads only facts the backends already collected: nothing leaves the machine.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from karmel.core.model import (
    AptRepo, FileFacts, FlatpakFacts, FlatpakKind, InstalledItem, SnapFacts, Source,
)
from karmel.i18n import _


class TrustLevel(enum.IntEnum):
    """Ordered, so the lowest of several levels is min()."""

    RISKY = 0
    UNVERIFIED = 1
    LIKELY_SAFE = 2
    TRUSTED = 3


@dataclass(frozen=True)
class Evidence:
    """One rule that applied: what it says and the highest level it allows."""

    text: str
    level: TrustLevel


@dataclass(frozen=True)
class TrustRating:
    level: TrustLevel
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Rule:
    applies: Callable[[InstalledItem], bool]
    highest_level: TrustLevel
    evidence: str | Callable[[InstalledItem], str]  # a function when it names facts of the item


# -- conditions on facts ----------------------------------------------------

def _apt(item: InstalledItem, keep: Callable[[AptRepo], bool]) -> bool:
    return item.source is Source.APT and any(keep(r) for r in item.apt_repos)


# ponytail: origin strings are what the Release file claims; apt's signature
# check is what makes a claim believable, hence `signed` in every rule.
def _is_ubuntu(r: AptRepo) -> bool:
    return r.signed and r.origin == "Ubuntu"


def _is_esm(r: AptRepo) -> bool:
    return r.signed and r.origin.startswith("UbuntuESM")  # Ubuntu Pro: infra and apps


def _is_ppa(r: AptRepo) -> bool:
    return r.origin.startswith("LP-PPA-") or r.site.endswith(
        ("ppa.launchpad.net", "ppa.launchpadcontent.net"))


def _is_signed_third_party(r: AptRepo) -> bool:
    return r.signed and not (_is_ubuntu(r) or _is_esm(r) or _is_ppa(r))


def _snap(item: InstalledItem, keep: Callable[[SnapFacts], bool]) -> bool:
    return item.source is Source.SNAP and item.snap is not None and keep(item.snap)


def _file(item: InstalledItem, keep: Callable[[FileFacts], bool]) -> bool:
    return item.file_facts is not None and keep(item.file_facts)


# snapd channels are track/risk[/branch], and the track may be left out ("stable").
def _risk(channel: str) -> str:
    return next((p for p in channel.split("/") if p in ("stable", "candidate", "beta", "edge")), "")


def _is_devmode(f: SnapFacts) -> bool:
    return f.devmode or f.confinement == "devmode"


# ponytail: a hand-picked list of interfaces that reach beyond the snap's own sandbox;
# `home` and `network` are left out because ordinary apps use them.
POWERFUL_INTERFACES = {
    "account-control": _("Connected to the account-control interface, which can change "
                         "user accounts."),
    "block-devices": _("Connected to the block-devices interface, which gives access to disks."),
    "docker-support": _("Connected to the docker-support interface, which allows container "
                        "tooling that can reach most of the system."),
    "kernel-module-control": _("Connected to the kernel-module-control interface, which can "
                               "load code into the kernel."),
    "kubernetes-support": _("Connected to the kubernetes-support interface, which allows "
                            "container tooling that can reach most of the system."),
    "lxd-support": _("Connected to the lxd-support interface, which allows full control "
                     "of containers."),
    "network-control": _("Connected to the network-control interface, which can reconfigure "
                         "the network."),
    "personal-files": _("Connected to the personal-files interface, which gives access to "
                        "chosen files in your home folder."),
    "snapd-control": _("Connected to the snapd-control interface, which can install and "
                       "remove other snaps."),
    "system-files": _("Connected to the system-files interface, which gives access to "
                      "chosen system files."),
}


# -- shipped privileges: any Source ----------------------------------------

def _from_ubuntu_archive(item: InstalledItem) -> bool:
    return _apt(item, lambda r: _is_ubuntu(r) or _is_esm(r))


def _listed(paths: tuple[str, ...], shown: int = 3) -> str:
    more = len(paths) - shown
    return ", ".join(paths[:shown]) + (_(" and {n} more").format(n=more) if more > 0 else "")


# (the item's list of such parts, the Evidence text for it)
_PRIVILEGES: tuple[tuple[Callable[[InstalledItem], tuple[str, ...]], str], ...] = (
    (lambda i: i.privileges.setuid_files,
     _("This item ships a setuid or setgid program ({paths}), which runs with more "
       "privilege than the person who starts it.")),
    (lambda i: i.privileges.root_services,
     _("This item ships a system service that runs as root ({paths}).")),
    (lambda i: i.privileges.autostart_entries,
     _("This item ships an autostart entry ({paths}), so it starts when you log in.")),
)


def _privilege_rules() -> tuple[Rule, ...]:
    """Always Evidence; a cap at Likely safe unless the Ubuntu archive ships it."""
    return tuple(
        Rule(lambda i, parts=parts, archive=archive:
             bool(parts(i)) and _from_ubuntu_archive(i) is archive,
             TrustLevel.TRUSTED if archive else TrustLevel.LIKELY_SAFE,
             lambda i, parts=parts, text=text: text.format(paths=_listed(parts(i))))
        for parts, text in _PRIVILEGES for archive in (True, False))


def _flatpak(item: InstalledItem, keep: Callable[[FlatpakFacts], bool]) -> bool:
    return item.source is Source.FLATPAK and item.flatpak is not None and keep(item.flatpak)


def _on_flathub(f: FlatpakFacts) -> bool:
    host = urlparse(f.origin_url or "").hostname or ""
    return host == "flathub.org" or host.endswith(".flathub.org")


def _is_app(f: FlatpakFacts) -> bool:
    return f.kind is FlatpakKind.APP


# Permission entries look like "home", "host-os:ro", "!home" (a denial, which never matches).
def _has_fs(name: str) -> Callable[[FlatpakFacts], bool]:
    return lambda f: any(e.split(":")[0] == name for e in f.permissions.filesystems)


def _talks_to(bus: str) -> Callable[[FlatpakFacts], bool]:
    return lambda f: any(n == bus and p in ("talk", "own") for n, p in f.permissions.session_bus)


# ponytail: permissions come from the app's own metadata; user overrides are not applied.
SANDBOX_ESCAPES: tuple[tuple[Callable[[FlatpakFacts], bool], str], ...] = (
    (_has_fs("host"), _("Can access your whole computer's files (host filesystem access).")),
    (_has_fs("host-os"), _("Can access the system's own files (host-os filesystem access).")),
    (_has_fs("home"), _("Can access everything in your home folder.")),
    (lambda f: "all" in f.permissions.devices,
     _("Can access all devices, including cameras, disks and input devices.")),
    (_talks_to("org.freedesktop.Flatpak"),
     _("Can talk to the Flatpak portal, which lets it start programs outside its sandbox.")),
    (lambda f: "session-bus" in f.permissions.sockets,
     _("Has full access to the session bus, so it can talk to your other running programs.")),
    (lambda f: "system-bus" in f.permissions.sockets,
     _("Has full access to the system bus, so it can talk to system services.")),
)


# -- the rules ---------------------------------------------------------------

RULES: tuple[Rule, ...] = (
    Rule(lambda i: _apt(i, lambda r: _is_ubuntu(r) and r.component in ("main", "restricted")),
         TrustLevel.TRUSTED,
         _("From the Ubuntu archive (main or restricted), which Canonical maintains "
           "and supports with security updates.")),
    Rule(lambda i: _apt(i, _is_esm),
         TrustLevel.TRUSTED,
         _("Covered by Ubuntu Pro (ESM) security updates.")),
    Rule(lambda i: _apt(i, lambda r: _is_ubuntu(r) and r.component in ("universe", "multiverse"))
         and not _apt(i, _is_esm),
         TrustLevel.LIKELY_SAFE,
         _("From the Ubuntu archive (universe or multiverse) with no Ubuntu Pro (ESM) "
           "coverage, so it does not get guaranteed security updates.")),
    Rule(lambda i: _apt(i, _is_signed_third_party),
         TrustLevel.LIKELY_SAFE,
         _("From a signed third-party repository: the packages are authentic to that "
           "repository, but Ubuntu does not review them.")),
    Rule(lambda i: _apt(i, _is_ppa),
         TrustLevel.UNVERIFIED,
         _("From a PPA: personal package archives are uploaded by individuals and "
           "are not reviewed by Ubuntu.")),
    Rule(lambda i: _apt(i, lambda r: not r.signed),
         TrustLevel.UNVERIFIED,
         _("From a repository whose signature is not verified.")),
    Rule(lambda i: i.source is Source.APT and not i.apt_repos,
         TrustLevel.UNVERIFIED,
         _("This version is available from no configured repository (a local .deb, "
           "a removed repository, or a version no longer offered).")),
    # -- integrity: checksums of the installed files (see core/checksums.py) --
    Rule(lambda i: i.checksums is not None and not i.checksums.done,
         TrustLevel.TRUSTED,
         _("Checking…")),
    Rule(lambda i: bool(i.checksums and i.checksums.failed),
         TrustLevel.RISKY,
         lambda i: _("These installed files do not match the checksums of their package: {files}.")
         .format(files=", ".join(i.checksums.failed))),
    Rule(lambda i: bool(i.checksums and i.checksums.done and i.checksums.checked
                        and not i.checksums.failed),
         TrustLevel.TRUSTED,
         _("The installed files match the checksums of their package "
           "(configuration files are not checked).")),
    Rule(lambda i: bool(i.checksums and i.checksums.unreadable),
         TrustLevel.TRUSTED,
         lambda i: _("These files could not be read, so they were not checked: {files}.")
         .format(files=", ".join(i.checksums.unreadable))),
    # Snap
    Rule(lambda i: _snap(i, lambda f: f.publisher_validation in ("verified", "starred")
                         and f.confinement == "strict")
         and _risk(i.channel) == "stable",
         TrustLevel.TRUSTED,
         _("From a verified or starred publisher, strictly confined, on the stable channel.")),
    Rule(lambda i: _snap(i, lambda f: f.store_signed
                         and f.publisher_validation not in ("verified", "starred")),
         TrustLevel.LIKELY_SAFE,
         _("The publisher is not verified or starred by the Snap Store.")),
    Rule(lambda i: _snap(i, lambda f: f.confinement == "classic"),
         TrustLevel.LIKELY_SAFE,
         _("Uses classic confinement, so it is not sandboxed from your system.")),
    Rule(lambda i: i.source is Source.SNAP and _risk(i.channel) in ("candidate", "beta", "edge"),
         TrustLevel.LIKELY_SAFE,
         _("Tracks a candidate, beta or edge channel, which is not the publisher's "
           "stable release.")),
    *(Rule(lambda i, name=name: _snap(i, lambda f: name in f.connected_interfaces),
           TrustLevel.LIKELY_SAFE, text)
      for name, text in POWERFUL_INTERFACES.items()),
    Rule(lambda i: _snap(i, _is_devmode),
         TrustLevel.UNVERIFIED,
         _("Runs in devmode, so its sandbox is switched off.")),
    Rule(lambda i: _snap(i, lambda f: not f.store_signed),
         TrustLevel.UNVERIFIED,
         _("Installed locally without a store signature, so nothing vouches for it.")),
    # AppImage and Manual Install: no package manager vouches for the file
    Rule(lambda i: _file(i, lambda f: True),
         TrustLevel.UNVERIFIED,
         lambda i: _("Installed outside any package manager, at {path} and owned by {owner}, "
                     "so nothing vouches for it.").format(
             path=i.file_facts.path, owner=i.file_facts.owner)),
    Rule(lambda i: _file(i, lambda f: f.world_writable),
         TrustLevel.RISKY,
         lambda i: _("{path} can be changed by any user on this machine, so it could be "
                     "swapped for something harmful.").format(path=i.file_facts.path)),
    Rule(lambda i: _file(i, lambda f: f.setuid),
         TrustLevel.RISKY,
         lambda i: _("{path} is setuid, so it runs with its owner's privileges "
                     "whoever starts it.").format(path=i.file_facts.path)),
    Rule(lambda i: _file(i, lambda f: f.setgid),
         TrustLevel.RISKY,
         lambda i: _("{path} is setgid, so it runs with its group's privileges "
                     "whoever starts it.").format(path=i.file_facts.path)),
    *_privilege_rules(),
    # Flatpak
    Rule(lambda i: _flatpak(i, lambda f: _on_flathub(f) and f.flathub_verified is True),
         TrustLevel.TRUSTED,
         _("Verified on Flathub: Flathub has confirmed the publisher is the app's developer.")),
    Rule(lambda i: _flatpak(i, lambda f: _on_flathub(f) and _is_app(f) and f.flathub_verified is False),
         TrustLevel.LIKELY_SAFE,
         _("From Flathub, but the publisher is not verified there.")),
    Rule(lambda i: _flatpak(i, lambda f: _on_flathub(f) and _is_app(f) and f.flathub_verified is None),
         TrustLevel.LIKELY_SAFE,
         _("From Flathub, but verification status unknown offline.")),
    Rule(lambda i: _flatpak(i, lambda f: _on_flathub(f) and not _is_app(f)
                            and f.flathub_verified is None),
         TrustLevel.LIKELY_SAFE,
         _("From Flathub, which has no publisher verification for runtimes and extensions.")),
    Rule(lambda i: _flatpak(i, lambda f: bool(f.origin_url) and not _on_flathub(f)
                            and f.remote_gpg_verify is True),
         TrustLevel.LIKELY_SAFE,
         _("From another remote than Flathub whose packages are GPG-verified.")),
    Rule(lambda i: _flatpak(i, lambda f: f.remote_gpg_verify is False),
         TrustLevel.UNVERIFIED,
         _("From a remote that is set up without GPG verification.")),
    Rule(lambda i: _flatpak(i, lambda f: f.remote_gpg_verify is None),
         TrustLevel.UNVERIFIED,
         _("The remote it came from is no longer configured, so nothing vouches for it.")),
    Rule(lambda i: _flatpak(i, lambda f: f.from_bundle),
         TrustLevel.UNVERIFIED,
         _("Installed from a bundle file, not from a remote.")),
    *(Rule(lambda i, keep=keep: _flatpak(i, keep), TrustLevel.LIKELY_SAFE, text)
      for keep, text in SANDBOX_ESCAPES),
    Rule(lambda i: _flatpak(i, lambda f: bool(f.end_of_life)),
         TrustLevel.LIKELY_SAFE,
         _("It has reached end of life and no longer gets updates.")),
    Rule(lambda i: _flatpak(i, lambda f: bool(f.runtime_end_of_life)),
         TrustLevel.LIKELY_SAFE,
         _("The runtime it runs on has reached end of life and no longer gets security updates.")),
)

_NO_RULE = Evidence(
    _("Nothing is known about where this came from."), TrustLevel.UNVERIFIED)


def rate(item: InstalledItem) -> TrustRating:
    evidence = tuple(
        Evidence(r.evidence(item) if callable(r.evidence) else r.evidence, r.highest_level)
        for r in RULES if r.applies(item)
    )
    evidence = evidence or (_NO_RULE,)
    return TrustRating(min(e.level for e in evidence), evidence)
