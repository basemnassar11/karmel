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

from karmel.core.model import AptRepo, InstalledItem, Source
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
