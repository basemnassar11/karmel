import threading

from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.operation_worker import OperationWorker
from tests.ui.test_scan_worker import run_until_finished


class FakeLauncher:
    def __init__(self, outcome=Outcome(OutcomeKind.DONE, removed=("app",)), crash=False):
        self.outcome, self.crash = outcome, crash
        self.ran_on = None
        self.plan = None
        self.cancelled = False

    def run(self, plan, on_event=None):
        self.ran_on, self.plan = threading.current_thread(), plan
        on_event({"event": "phase", "phase": "changing", "cancellable": False})
        if self.crash:
            raise RuntimeError("boom")
        return self.outcome

    def cancel(self):
        self.cancelled = True
        return True


def test_the_launcher_runs_off_the_ui_thread_and_events_and_outcome_come_back_on_it():
    launcher, events, outcomes = FakeLauncher(), [], []
    main = threading.current_thread()

    def start(finish):
        done = finish("done")
        w = OperationWorker(
            launcher, "the-plan",
            on_event=lambda e: events.append((e["phase"], threading.current_thread())),
            on_done=lambda o: (outcomes.append((o, threading.current_thread())), done()))
        w.start()
        return w

    _, outcome = run_until_finished(start)

    assert outcome == ["done"]
    assert launcher.plan == "the-plan"
    assert launcher.ran_on is not main
    assert events == [("changing", main)]
    assert outcomes[0][0].kind is OutcomeKind.DONE and outcomes[0][1] is main


def test_a_launcher_that_crashes_is_reported_as_a_failure_with_the_state_unknown():
    outcomes = []

    def start(finish):
        done = finish("done")
        w = OperationWorker(FakeLauncher(crash=True), "plan", on_event=lambda e: None,
                            on_done=lambda o: (outcomes.append(o), done()))
        w.start()
        return w

    run_until_finished(start)

    assert outcomes[0].kind is OutcomeKind.FAILED
    assert "boom" in outcomes[0].message
    assert not outcomes[0].nothing_changed


def test_cancel_goes_to_the_launcher():
    launcher = FakeLauncher()
    worker = OperationWorker(launcher, "plan", on_event=lambda e: None, on_done=lambda o: None)

    assert worker.cancel() is True
    assert launcher.cancelled
