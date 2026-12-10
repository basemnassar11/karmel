"""Run one blocking call on a worker thread; report back on the GLib main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable

from gi.repository import GLib


class BackgroundCall:
    """Callbacks run on the main loop, never on the worker thread."""

    def __init__(self, fn: Callable, *, on_done: Callable, on_failed: Callable[[Exception], None]):
        self._fn = fn
        self._on_done = on_done
        self._on_failed = on_failed

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            result = self._fn()
        except Exception as error:  # reported to the UI, which shows it
            GLib.idle_add(self._once, self._on_failed, error)
        else:
            GLib.idle_add(self._once, self._on_done, result)

    @staticmethod
    def _once(fn, *args):
        fn(*args)
        return GLib.SOURCE_REMOVE
