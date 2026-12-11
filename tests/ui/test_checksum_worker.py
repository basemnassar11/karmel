import threading

from gi.repository import GLib

from karmel.backends.checksums import ChecksumCache
from karmel.core.model import InstalledItem, Source
from karmel.ui.checksum_worker import ChecksumWorker

TOOL = InstalledItem("tool", "1.0", Source.APT, 1, True)


def run(root, start_worker):
    loop = GLib.MainLoop()
    outcome = []

    def finish(kind):
        def cb(*args):
            outcome.append((kind, threading.current_thread() is threading.main_thread(), args))
            loop.quit()
        return cb

    worker = start_worker(finish)
    GLib.timeout_add_seconds(10, loop.quit)
    loop.run()
    return worker, outcome


def test_results_arrive_together_on_the_main_loop_once_everything_is_checked(tool_root):
    def start(finish):
        w = ChecksumWorker(tool_root, [TOOL], ChecksumCache(), on_done=finish("done"))
        w.start()
        return w

    _, [(kind, on_main, (results,))] = run(tool_root, start)

    assert kind == "done" and on_main
    assert results["tool"].checked == 2


def test_the_check_runs_off_the_ui_thread_at_idle_io_priority(tool_root, monkeypatch):
    import karmel.ui.checksum_worker as module

    seen = []
    monkeypatch.setattr(module, "lower_io_priority", lambda: seen.append(threading.current_thread()))

    def start(finish):
        w = ChecksumWorker(tool_root, [TOOL], ChecksumCache(), on_done=finish("done"))
        w.start()
        return w

    run(tool_root, start)

    assert seen and seen[0] is not threading.main_thread()


def test_a_cancelled_check_reports_nothing(tool_root):
    reported = []

    worker = ChecksumWorker(tool_root, [TOOL], ChecksumCache(), on_done=reported.append)
    worker.cancel()
    worker.start()
    loop = GLib.MainLoop()
    GLib.timeout_add(300, loop.quit)
    loop.run()

    assert reported == []
