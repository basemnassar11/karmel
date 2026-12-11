"""Merge every available Source's Installed Items into one Inventory."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from karmel.backends.base import CancelledFn, ProgressFn, SourceBackend
from karmel.core.classification import is_application
from karmel.core.model import CHECKING, ChecksumCheck, InstalledItem, Source, TrustRating
from karmel.core.trust import rate


@dataclass
class Inventory:
    items: list[InstalledItem] = field(default_factory=list)
    unavailable: list[Source] = field(default_factory=list)

    @property
    def applications(self) -> list[InstalledItem]:
        return [i for i in self.items if is_application(i)]

    @property
    def system_components(self) -> list[InstalledItem]:
        return [i for i in self.items if not is_application(i)]

    def visible(self, show_system: bool) -> list[InstalledItem]:
        return self.items if show_system else self.applications

    def apply_checksums(self, results: dict[str, ChecksumCheck]) -> None:
        """Take in checksum results by APT package name and rate those items again."""
        self.items = [
            _rated(replace(i, checksums=results[i.name]))
            if i.source is Source.APT and i.name in results else i
            for i in self.items
        ]


def scan(
    backends: Iterable[SourceBackend],
    progress: ProgressFn | None = None,
    cancelled: CancelledFn | None = None,
) -> Inventory:
    """List every available Source; an unavailable one is noted and skipped.

    progress(done, total) is forwarded from each backend in turn.
    Raises ScanCancelled when cancelled() turns true.
    """
    inventory = Inventory()
    for backend in backends:
        if not backend.is_available():
            inventory.unavailable.append(backend.source)
            continue
        inventory.items += [
            _rated(replace(i, checksums=CHECKING) if i.source is Source.APT else i)
            for i in backend.list_items(progress, cancelled)
        ]
    return inventory


def _rated(item: InstalledItem) -> InstalledItem:
    return replace(item, trust_rating=TrustRating[rate(item).level.name])  # same four names
