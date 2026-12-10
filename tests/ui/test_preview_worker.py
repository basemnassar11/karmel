import threading

from karmel.backends.base import SimulationCancelled, SourceBackend
from karmel.core.model import InstalledItem, RemovalMode, Simulation, Source
from karmel.core.protected import MachineFacts
from karmel.ui.preview_worker import PreviewWorker
from tests.ui.test_scan_worker import run_until_finished

ITEM = InstalledItem("app", "1", Source.APT, 0, True)


class FakeBackend(SourceBackend):
    source = Source.APT

    def __init__(self, gate=None):
        self.gate = gate
        self.ran_on = None
        self.keep = None

    def is_available(self):
        return True

    def list_items(self, progress=None, cancelled=None):
        return []

    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None):
        self.ran_on = threading.current_thread()
        self.keep = keep
        if self.gate:
            self.gate.wait(5)
            if cancelled():
                raise SimulationCancelled
        progress(1, 1)
        return Simulation(space_freed=7)

    def execute(self, item): ...


def test_planning_runs_off_the_ui_thread_and_reports_progress_and_the_preview():
    backend = FakeBackend()
    progress, previews = [], []

    def start(finish):
        done = finish("done")
        w = PreviewWorker(backend, ITEM, RemovalMode.REMOVE, frozenset({"lib"}), machine=MachineFacts(),
                          on_progress=lambda d, t: progress.append((d, t)),
                          on_done=lambda p: (previews.append(p), done()),
                          on_cancelled=finish("cancelled"), on_failed=finish("failed"))
        w.start()
        return w

    _, outcome = run_until_finished(start)

    assert outcome == ["done"]
    assert progress == [(1, 1)]
    assert previews[0].space_freed == 7
    assert backend.keep == frozenset({"lib"})
    assert backend.ran_on is not threading.main_thread()


def test_planning_can_be_cancelled():
    gate = threading.Event()

    def start(finish):
        w = PreviewWorker(FakeBackend(gate), ITEM, RemovalMode.REMOVE, frozenset(), machine=MachineFacts(),
                          on_progress=lambda d, t: None, on_done=finish("done"),
                          on_cancelled=finish("cancelled"), on_failed=finish("failed"))
        w.start()
        w.cancel()
        gate.set()
        return w

    _, outcome = run_until_finished(start)

    assert outcome == ["cancelled"]


def test_the_system_root_reaches_planning(tmp_path):
    def start(finish):
        done = finish("done")
        w = PreviewWorker(FakeBackend(), ITEM, RemovalMode.REMOVE, frozenset(), machine=MachineFacts(),
                          system_root=tmp_path, on_progress=lambda d, t: None,
                          on_done=lambda p: (previews.append(p), done()),
                          on_cancelled=finish("cancelled"), on_failed=finish("failed"))
        w.start()
        return w

    previews = []
    run_until_finished(start)

    assert previews[0].cleanup_steps[-1].kind.name == "LEFT_BEHIND"
