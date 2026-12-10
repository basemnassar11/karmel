import threading

from gi.repository import GLib

from karmel.backends.base import ScanCancelled, SourceBackend
from karmel.core.model import InstalledItem, Source
from karmel.ui.scan_worker import ScanWorker


class FakeBackend(SourceBackend):
    source = Source.APT

    def __init__(self, gate: threading.Event | None = None):
        self.gate = gate
        self.listed_on = None

    def is_available(self):
        return True

    def list_items(self, progress=None, cancelled=None):
        self.listed_on = threading.current_thread()
        if self.gate:
            self.gate.wait(5)
            if cancelled():
                raise ScanCancelled
        progress(1, 1)
        return [InstalledItem("htop", "1", Source.APT, 0, True)]

    def simulate(self, item): ...
    def execute(self, item): ...


def run_until_finished(start):
    """Run a GLib main loop until the worker reports an outcome; return it."""
    loop = GLib.MainLoop()
    outcome = []

    def finish(kind):
        def cb(*args):
            outcome.append(kind)
            loop.quit()
        return cb

    worker = start(finish)
    GLib.timeout_add_seconds(10, loop.quit)
    loop.run()
    return worker, outcome


def test_scan_runs_off_the_ui_thread_and_reports_progress_and_result():
    backend = FakeBackend()
    progress = []

    def start(finish):
        w = ScanWorker([backend], on_progress=lambda d, t: progress.append((d, t)),
                       on_done=finish("done"), on_cancelled=finish("cancelled"),
                       on_failed=finish("failed"))
        w.start()
        return w

    _, outcome = run_until_finished(start)

    assert outcome == ["done"]
    assert progress == [(1, 1)]
    assert backend.listed_on is not threading.main_thread()


def test_scan_can_be_cancelled():
    gate = threading.Event()

    def start(finish):
        w = ScanWorker([FakeBackend(gate)], on_progress=lambda d, t: None,
                       on_done=finish("done"), on_cancelled=finish("cancelled"),
                       on_failed=finish("failed"))
        w.start()
        w.cancel()
        gate.set()
        return w

    _, outcome = run_until_finished(start)

    assert outcome == ["cancelled"]
