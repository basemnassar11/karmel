"""Run a confirmed Operation (pkexec and the helper) on a worker thread; report on the GLib main loop."""

from __future__ import annotations

import threading
from collections.abc import Callable

from gi.repository import GLib

from karmel.helper.protocol import Plan
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome, OutcomeKind


class OperationWorker:
    """One Operation. Callbacks run on the main loop, never on the worker thread."""

    def __init__(
        self,
        launcher: Launcher,
        plan: Plan,
        *,
        on_event: Callable[[dict], None],
        on_done: Callable[[Outcome], None],
    ):
        self._launcher = launcher
        self._plan = plan
        self._on_event = on_event
        self._on_done = on_done

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self) -> bool:
        """Ask to stop; False when it is too late (the system is changing)."""
        return self._launcher.cancel()

    def _run(self) -> None:
        try:
            outcome = self._launcher.run(
                self._plan, lambda event: GLib.idle_add(self._once, self._on_event, event))
        except Exception as error:  # the launcher handles pkexec failures; this is a bug
            outcome = Outcome(
                OutcomeKind.FAILED, _("Something went wrong: {error}").format(error=error),
                state=_("The state of the software is unknown. Run Repair to check it."))
        GLib.idle_add(self._once, self._on_done, outcome)

    @staticmethod
    def _once(fn, *args):
        fn(*args)
        return GLib.SOURCE_REMOVE
