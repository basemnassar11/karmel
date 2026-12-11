"""Run an inventory scan on a worker thread; report back on the GLib main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable

from gi.repository import GLib

from karmel.backends.base import ScanCancelled, SourceBackend
from karmel.core.inventory import Inventory, scan


class ScanWorker:
    """Callbacks run on the main loop, never on the worker thread."""

    def __init__(
        self,
        backends: Iterable[SourceBackend],
        *,
        on_progress: Callable[[int, int], None],
        on_done: Callable[[Inventory], None],
        on_cancelled: Callable[[], None],
        on_failed: Callable[[Exception], None],
    ):
        self._backends = list(backends)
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
            inventory = scan(self._backends, self._progress, self._cancel.is_set)
        except ScanCancelled:
            GLib.idle_add(self._once, self._on_cancelled)
        except Exception as error:  # reported to the UI, which shows it
            GLib.idle_add(self._once, self._on_failed, error)
        else:
            GLib.idle_add(self._once, self._on_done, inventory)

    def _progress(self, done: int, total: int) -> None:
        # Thousands of packages: update the bar every 25 items and at the end.
        if done % 25 == 0 or done == total:
            GLib.idle_add(self._once, self._on_progress, done, total)

    @staticmethod
    def _once(fn, *args):
        fn(*args)
        return GLib.SOURCE_REMOVE
