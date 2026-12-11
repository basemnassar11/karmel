"""The one interface every Source backend implements."""

from __future__ import annotations

import abc
from collections.abc import Callable, Mapping

from karmel.core.model import InstalledItem, RemovalMode, Simulation, Source
from karmel.core.reinstall import Offer

# progress(done, total) reports scan progress; cancelled() says whether to stop.
ProgressFn = Callable[[int, int], None]
CancelledFn = Callable[[], bool]


class ScanCancelled(Exception):
    """Raised by list_items when the caller's cancelled() returned True."""


class SimulationCancelled(Exception):
    """Raised by simulate when the caller's cancelled() returned True."""


class SourceBackend(abc.ABC):
    """Reads one Source. A Source missing from the machine reports unavailable."""

    source: Source

    @abc.abstractmethod
    def is_available(self) -> bool: ...

    @abc.abstractmethod
    def list_items(
        self,
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> list[InstalledItem]:
        """List the Installed Items; raise ScanCancelled if cancelled() turns true."""

    @abc.abstractmethod
    def simulate(
        self,
        item: InstalledItem,
        mode: RemovalMode,
        keep: frozenset[str] = frozenset(),
        progress: ProgressFn | None = None,
        cancelled: CancelledFn | None = None,
    ) -> Simulation:
        """Simulate removing item in the given mode without changing anything.

        keep names Orphaned Dependencies to keep (unticked in the Preview).
        Raise SimulationCancelled if cancelled() turns true.
        """

    @abc.abstractmethod
    def execute(self, item: InstalledItem):
        """Remove item for real. Only ever called from the privileged helper."""

    def offer(self, item: str, details: Mapping[str, object]) -> Offer:
        """What this Source offers now for a removed item: `item` as the History named it (a
        package name, a snap name, a Flatpak ref) and `details` as it recorded them. Read-only.
        Only the Sources a Reinstall can use (APT, Snap, Flatpak) implement it."""
        raise NotImplementedError(f"{self.source.label} items cannot be reinstalled")
