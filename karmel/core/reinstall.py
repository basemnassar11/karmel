"""Reinstall planning (GLOSSARY.md: Reinstall): putting a removed item back from the same Source.

The History says what was removed and from where; the Source's own backend says what it offers
now (`SourceBackend.offer`, read-only). This turns the two into a Preview, with the reasons a
Reinstall is refused, the notes the user reads first, and the fingerprint the helper compares.
No GUI, no root, no I/O beyond the backend.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from karmel.core import model
from karmel.core.fingerprint import digest
from karmel.core.model import Source
from karmel.history import HistoryEntry
from karmel.i18n import _

if TYPE_CHECKING:
    from karmel.backends.base import SourceBackend

REINSTALLABLE = tuple(s.wire for s in (Source.APT, Source.SNAP, Source.FLATPAK))  # wire names, as History records them
FILE_SOURCES = tuple(s.wire for s in model.FILE_SOURCES)


@dataclass(frozen=True)
class Offer:
    """What a Source offers for a removed item right now, as a fresh read. Changes nothing.

    installed: the item is installed again already.
    offered: the Source still offers it (same repository, snap channel or Flatpak remote).
    version: the offered version, for people; "" when the Source does not tell.
    build: what tells two builds apart (a deb or snap version, a Flatpak commit).
    where: the snap channel or the Flatpak remote the item comes from; "" for APT.
    dependencies: APT only: packages installed along with it, marked as installed automatically.
    snapshot: snap only: the id of the backup snapshot snapd still has; 0 for none.
    problem: a plain reason it cannot go in even though it is offered.
    """

    installed: bool = False
    offered: bool = False
    version: str = ""
    build: str = ""
    where: str = ""
    dependencies: tuple[str, ...] = ()
    snapshot: int = 0
    problem: str = ""


@dataclass(frozen=True)
class ReinstallPreview:
    """The simulated result of a Reinstall. `refused` set means it never runs."""

    entry: HistoryEntry
    offer: Offer | None
    refused: str = ""
    warnings: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return display_name(self.entry)

    @property
    def fingerprint(self) -> str:
        return reinstall_fingerprint(self.entry.items[0], self.entry.source, self.offer)

    @property
    def snapshot_offered(self) -> bool:
        return bool(self.offer and self.offer.snapshot)


def display_name(entry: HistoryEntry) -> str:
    item = entry.items[0] if entry.items else ""
    return item.split("/")[1] if entry.source == "flatpak" and item.count("/") == 3 else item


def blocked_reason(entry: HistoryEntry) -> str:
    """Why this History record can never be reinstalled, from the record alone; "" when it can."""
    if entry.kind != "remove" or entry.status != "done" or len(entry.items) != 1:
        return _("Only a finished removal can be reinstalled.")
    if entry.source in FILE_SOURCES:
        return _("AppImages and Manual Installs can't be reinstalled: Karmel has no Source to fetch them from.")
    if entry.source not in REINSTALLABLE:
        return _("This record does not say where the item came from, so it can't be reinstalled.")
    return ""


def plan_reinstall(entry: HistoryEntry, backend: SourceBackend | None) -> ReinstallPreview:
    """The Preview of reinstalling what `entry` removed. `backend` is the entry's Source
    (None is fine when blocked_reason already says no)."""
    if reason := blocked_reason(entry):
        return ReinstallPreview(entry, None, refused=reason)
    offer = backend.offer(entry.items[0], entry.details)
    return ReinstallPreview(entry, offer, refusal(entry, offer), _warnings(entry, offer))


def refusal(entry: HistoryEntry, offer: Offer) -> str:
    """Why this offer cannot be installed ("" when it can): already installed, not offered, a problem."""
    name = display_name(entry)
    if offer.installed:
        return _("{name} is installed again already.").format(name=name)
    if offer.problem:
        return offer.problem
    if not offer.offered:
        return _("{name} is no longer offered by the Source it came from.").format(name=name)
    return ""


def _warnings(entry: HistoryEntry, offer: Offer) -> tuple[str, ...]:
    notes = []
    if offer.offered and offer.build and offer.build != entry.details.get("build"):
        notes.append(_("A different version is offered now ({new}) from the one you removed ({old}).").format(
            new=offer.version or _("a different build"), old=entry.details.get("version") or _("unknown")))
    if entry.source == "snap" and offer.offered and not offer.snapshot:
        notes.append(_("snapd keeps no backup of its data, so it comes back empty."))
    notes.extend(
        _("{folder}: in your Trash, not restored automatically").format(folder=s.home_folder)
        for s in entry.steps if s.name == "user_data" and s.outcome == "done" and s.home_folder)
    return tuple(notes)


def reinstall_fingerprint(item: str, source: str, offer: Offer | None) -> str:
    """The window and the helper both compute this from their own read of the Source; any change
    in between (a new version, a snapshot gone) makes them disagree and nothing is changed."""
    facts = {"item": item, "source": source}
    if offer is not None:
        facts |= {
            "installed": offer.installed, "offered": offer.offered, "version": offer.version,
            "build": offer.build, "where": offer.where,
            "dependencies": sorted(offer.dependencies), "snapshot": offer.snapshot,
        }
    return digest(facts)
