"""Plan a Removal on a worker thread; report back on the GLib main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from gi.repository import GLib

from karmel.backends.base import SimulationCancelled, SourceBackend
from karmel.core.model import InstalledItem, Preview, RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts


class PreviewWorker:
    """One simulation. Callbacks run on the main loop, never on the worker thread.

    To re-plan after a tick change, cancel this worker and start a new one.
    """

    def __init__(
        self,
        backend: SourceBackend | Mapping[Source, SourceBackend],
        item: InstalledItem | Sequence[InstalledItem],
        mode: RemovalMode,
        keep: frozenset[str],
        machine: MachineFacts,
        *,
        inventory: Sequence[InstalledItem] = (),
        home: Path | None = None,
        system_root: Path | None = None,
        on_progress: Callable[[int, int], None],
        on_done: Callable[[Preview], None],
        on_cancelled: Callable[[], None],
        on_failed: Callable[[Exception], None],
    ):
        self._args = (backend, item, mode, keep)
        self._machine = machine
        self._leftovers = {"inventory": inventory, "home": home, "system_root": system_root}
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_cancelled = on_cancelled
        self._on_failed = on_failed
        self._cancel = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self) -> None:
        try:
            preview = plan_removal(
                *self._args, self._progress, self._cancel.is_set, machine=self._machine,
                **self._leftovers)
        except SimulationCancelled:
            GLib.idle_add(self._once, self._on_cancelled)
        except Exception as error:  # reported to the UI, which shows it
            GLib.idle_add(self._once, self._on_failed, error)
        else:
            GLib.idle_add(self._once, self._on_done, preview)

    def _progress(self, done: int, total: int) -> None:
        GLib.idle_add(self._once, self._on_progress, done, total)

    @staticmethod
    def _once(fn, *args):
        fn(*args)
        return GLib.SOURCE_REMOVE
