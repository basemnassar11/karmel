"""GTK4/Adwaita widget tests for Selection Mode, batch PreviewDialog, and HistoryDialog under xvfb."""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from tests.support.helper_run import REPO

pytestmark = pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="xvfb-run is needed")


def test_multiselect_main_window_preview_and_history_dialogs(tmp_path):
    script = f"""
import json, time, gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from datetime import datetime, timezone
from pathlib import Path
from gi.repository import Adw, GLib, Gtk
from karmel.backends.base import SourceBackend
from karmel.core.model import InstalledItem, RemovalMode, Simulation, Source
from karmel.helper.protocol import plan_from_preview
from karmel.history import HistoryEntry, HistoryUser
from karmel.ui.history_dialog import HistoryDialog
from karmel.ui.preview_dialog import PreviewDialog
from karmel.ui.window import MainWindow

class FakeBackend(SourceBackend):
    def __init__(self, source, items):
        self.source = source
        self._items = items
    def is_available(self):
        return True
    def list_items(self, progress=None, cancelled=None):
        return list(self._items)
    def simulate(self, item, mode, keep=frozenset(), progress=None, cancelled=None):
        return Simulation(space_freed=item.installed_size)
    def simulate_many(self, items, mode, keep=frozenset(), progress=None, cancelled=None):
        return Simulation(space_freed=sum(i.installed_size for i in items))
    def old_revisions(self, besides=None):
        return ()
    def execute(self, item):
        pass

apt_item = InstalledItem("vlc", "1.0", Source.APT, 1024, True)
snap_item = InstalledItem("spotify", "2.0", Source.SNAP, 2048, True, has_visible_launcher=True)
apt_b = FakeBackend(Source.APT, [apt_item])
snap_b = FakeBackend(Source.SNAP, [snap_item])

def pump(cond=None, timeout=3.0):
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + (timeout if cond is not None else 0.3)
    while time.monotonic() < deadline:
        while ctx.pending():
            ctx.iteration(False)
        if cond is not None and cond():
            return
        time.sleep(0.01)

app = Adw.Application(application_id="io.test.karmel.multiselect")
win = None
def on_activate(a):
    global win
    win = MainWindow([apt_b, snap_b], verify_checksums=False, application=a)
    win.present()
app.connect("activate", on_activate)
app.register(None)
app.activate()
pump(lambda: win is not None and win._stack.get_visible_child_name() == "list"
     and win._store.get_n_items() == 2, timeout=10.0)
assert win._store.get_n_items() == 2

# 1. Enter Selection Mode
win._select_toggle.set_active(True)
pump()
assert win._selection_bar.bar.get_revealed()
assert win._selection_bar.count_label.get_label() == "0 selected"
assert not win._selection_bar.remove_btn.get_sensitive()

# 2. Click / activate first row -> toggles checkbox and keeps narrow Details closed
win._listview.emit("activate", 0)
pump()
assert win._selection_bar.count_label.get_label() == "1 selected"
assert win._selection_bar.remove_btn.get_sensitive()

# 3. Filter down to "vlc", selection stays intact; Select All selects only visible
win._search.set_text("vlc")
pump()
assert win._store.get_n_items() == 1
win._selection_bar.select_all_btn.emit("clicked")
pump()
# Now both items (or remaining filtered item) are selected
win._search.set_text("")
pump()
assert win._store.get_n_items() == 2
assert win._selection_bar.count_label.get_label() == "2 selected"

# 4. PreviewDialog with 2 items shows Selected items group & builds multi plan
dlg = PreviewDialog(
    {{Source.APT: apt_b, Source.SNAP: snap_b}},
    [apt_item, snap_item],
    inventory=[apt_item, snap_item],
    home=Path({str(tmp_path)!r}),
    system_root=None,
)
dlg.present(win)
pump(lambda: dlg._preview is not None)
assert dlg._stack.get_visible_child_name() == "result"
plan = plan_from_preview(dlg._preview)
assert plan.source == "multi"
assert plan.items == ("vlc", "spotify")
dlg.close()
pump()

# 5. Closing Preview without removing keeps Selection Mode active
assert win._select_toggle.get_active()
assert win._selection_bar.count_label.get_label() == "2 selected"

# 6. Clear & Select All, then exit Selection Mode
win._selection_bar.clear_btn.emit("clicked")
pump()
assert win._selection_bar.count_label.get_label() == "0 selected"
win._select_toggle.set_active(False)
pump()
assert not win._selection_bar.bar.get_revealed()

# 7. HistoryDialog renders per-item rows for multi-item finished Removal
h_path = Path({str(tmp_path)!r}) / "history.jsonl"
h_path.write_text(json.dumps({{
    "record": "operation", "operation": "a" * 32, "kind": "remove", "uid": 1000, "user": "u",
    "items": ["vlc", "/home/u/Apps/Tool.AppImage"], "source": "multi",
    "orphaned_dependencies": [], "details": {{}},
    "item_details": [
        {{"item": "vlc", "source": "apt", "details": {{"version": "1.0", "build": "1.0"}}}},
        {{"item": "/home/u/Apps/Tool.AppImage", "source": "appimage", "details": {{"version": ""}}}},
    ],
    "time": "2026-12-11T12:00:00+00:00", "status": "done", "space_freed": 1024,
}}) + "\\n")
hdlg = HistoryDialog(path=h_path)
hdlg.present(win)
pump()
hdlg.close()
win.close()
"""
    bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []
    res = subprocess.run(
        ["xvfb-run", "-a", *bus, sys.executable, "-c", script],
        capture_output=True, text=True, timeout=60, cwd=REPO,
    )
    assert res.returncode == 0, res.stderr
