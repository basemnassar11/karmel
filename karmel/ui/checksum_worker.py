"""Verify APT checksums on a worker thread at idle I/O priority; report on the GLib main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from gi.repository import GLib

from karmel.backends.checksums import ChecksumCache, lower_io_priority, verify_items
from karmel.core.model import ChecksumCheck, InstalledItem


class ChecksumWorker:
    """on_done(results) runs on the main loop with every result by package name.

    One delivery at the end, not a trickle: each delivery rebuilds the list and
    would drop the user's selection. Cancelling delivers nothing.
    """

    def __init__(
        self,
        root: Path,
        items: Iterable[InstalledItem],
        cache: ChecksumCache,
        *,
        on_done: Callable[[dict[str, ChecksumCheck]], None],
    ):
        self._root = root
        self._items = list(items)
        self._cache = cache
        self._on_done = on_done
        self._cancel = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self) -> None:
        self._cancel.set()

    def _run(self) -> None:
        lower_io_priority()  # best effort: a kernel that refuses just runs at normal priority
        results: dict[str, ChecksumCheck] = {}
        verify_items(self._root, self._items, self._cache,
                     lambda item, check: results.__setitem__(item.name, check), self._cancel.is_set)
        if not self._cancel.is_set():
            GLib.idle_add(self._deliver, results)

    def _deliver(self, results: dict[str, ChecksumCheck]) -> bool:
        self._on_done(results)
        return GLib.SOURCE_REMOVE
