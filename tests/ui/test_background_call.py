import threading

from gi.repository import GLib

from karmel.ui.background import BackgroundCall


def run(fn):
    loop, got = GLib.MainLoop(), []

    def finish(kind):
        def cb(value):
            got.append((kind, value, threading.current_thread()))
            loop.quit()
        return cb

    BackgroundCall(fn, on_done=finish("done"), on_failed=finish("failed")).start()
    GLib.timeout_add_seconds(10, loop.quit)
    loop.run()
    return got[0]


def test_the_work_runs_off_the_ui_thread_and_the_result_comes_back_on_it():
    ran_on = []
    kind, value, thread = run(lambda: ran_on.append(threading.current_thread()) or 42)

    assert (kind, value) == ("done", 42)
    assert ran_on[0] is not threading.main_thread()
    assert thread is threading.main_thread()


def test_an_error_is_reported_not_swallowed():
    def boom():
        raise ValueError("no")

    kind, value, _ = run(boom)

    assert kind == "failed" and str(value) == "no"
