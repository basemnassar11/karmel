"""The one interface every Source backend implements."""

from __future__ import annotations

import abc
from collections.abc import Callable

from karmel.core.model import CleanupStep, InstalledItem, RemovalMode, Simulation, Source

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

    def cleanup_steps(self, item: InstalledItem) -> tuple[CleanupStep, ...]:
        """The Cleanup Steps this Source offers alongside removing item; none by default."""
        return ()

    @abc.abstractmethod
    def execute(self, item: InstalledItem):
        """Remove item for real. Only ever called from the privileged helper."""
