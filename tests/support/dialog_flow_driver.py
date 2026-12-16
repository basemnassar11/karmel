"""Drive the Preview dialog's confirm flow in a real GTK process (run under xvfb by
tests/ui/test_confirm_flow.py): click Remove with a fake pkexec, print the outcome page.

Usage: python -m tests.support.dialog_flow_driver <ok|dismissed> <fixture apt root>
"""

import os
import stat
import sys
import tempfile
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from karmel.backends.apt import AptBackend
from karmel.launcher import Launcher
from karmel.ui.preview_dialog import PreviewDialog
from tests.support.helper_run import REPO

AUTHORISED = 'while [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n'
SCRIPTS = {"ok": AUTHORISED, "dismissed": "exit 126\n"}

mode, root = sys.argv[1], sys.argv[2]
pkexec = Path(tempfile.mkdtemp()) / "pkexec"
pkexec.write_text("#!/bin/sh\n" + SCRIPTS[mode])
pkexec.chmod(pkexec.stat().st_mode | stat.S_IEXEC)
launcher = Launcher(
    str(pkexec), (sys.executable, "-m", "karmel.helper"),
    {"PATH": os.environ["PATH"], "PYTHONPATH": str(REPO), "KARMEL_HELPER_TEST_ROOT": root})
removed = []


def activate(app):
    window = Adw.ApplicationWindow(application=app)
    window.present()
    backend = AptBackend(root)
    item = next(i for i in backend.list_items() if i.name == "app")
    # The Preview looks at the fixture, never at this machine's own home folder and system.
    dialog = PreviewDialog(backend, item, backend.list_items(), launcher=launcher,
                           on_removed=lambda: removed.append(True),
                           home=Path(tempfile.mkdtemp()), system_root=Path(root))
    dialog.present(window)
    clicked = []

    def poll():
        page = dialog._stack.get_visible_child_name()
        if page == "result" and dialog._confirm.get_sensitive() and not clicked:
            clicked.append(True)
            dialog._confirm.emit("clicked")
        elif page == "outcome":
            print("OUTCOME", dialog._outcome.get_title(), "|", dialog._outcome.get_description(),
                  "| removed callback:", bool(removed), flush=True)
            print("OUTCOME_END", flush=True)
            app.quit()
            return False
        return True

    GLib.timeout_add(50, poll)
    GLib.timeout_add_seconds(20, lambda: (print("TIMEOUT"), app.quit()))


app = Adw.Application(application_id="io.github.basemnassar11.KarmelFlowTest", flags=0)
app.connect("activate", activate)
app.run([])
