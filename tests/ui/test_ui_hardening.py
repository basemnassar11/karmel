"""Hardening checks for extreme inputs, formatting guards, and narrow/RTL GTK layouts."""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from karmel.core.model import CleanupEntry, CleanupKind, CleanupStep, InstalledItem, LeftoverEntry, Preview, RemovalMode, Simulation, Source
from karmel.history import HistoryEntry, HistoryUser
from karmel.launcher import Outcome, OutcomeKind
from karmel.ui.cleanup_text import cleanup_space_text
from karmel.ui.details_text import details, overview_facts
from karmel.ui.history_text import describe_entry
from karmel.ui.preview_text import cleanup_step_text, space_summary
from karmel.ui.reinstall_text import reinstall_result_text
from karmel.ui.row_text import describe


def test_negative_sizes_never_overflow_or_appear_negative():
    item = InstalledItem("weird", "1.0", Source.APT, -100, True)
    assert describe(item).size == "0 bytes"
    assert dict(details(item))["Size"] == "0 bytes"

    preview = Preview(
        item=item, mode=RemovalMode.REMOVE,
        orphaned_dependencies=(), kept_dependencies=(), dependent_items=(),
        space_freed=-50,
        leftover_user_data=(LeftoverEntry(Path("/home/u/.config/weird"), -10, False),),
        cleanup_steps=(CleanupStep(CleanupKind.UNUSED_PACKAGES, (CleanupEntry("a", -5),)),),
    )
    assert "0 bytes" in space_summary(preview)
    assert cleanup_step_text(preview.cleanup_steps[0]) == ("Remove unused packages", "1 item, 0 bytes")


def test_out_of_range_date_and_empty_history_or_reinstall_fields_format_cleanly():
    old_item = InstalledItem("ancient", "1.0", Source.APT, 0, True, installed_date=datetime(1, 1, 1, tzinfo=timezone.utc))
    assert dict(overview_facts(old_item))["Installed or updated"]

    entry = HistoryEntry(
        id="h1", kind="remove", time=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        user=HistoryUser(1000, "u"), items=(), orphaned_dependencies=(), steps=(), status="done",
    )
    assert describe_entry(entry).title == "Removed Unknown item"

    reinstall_empty = Outcome(OutcomeKind.DONE, "Reinstalled.", installed=())
    assert reinstall_result_text(reinstall_empty).description == "The item was reinstalled."


def test_cleanup_space_text_ignores_negative_step_sizes():
    from karmel.core.system_cleanup import CleanupPreview
    preview = CleanupPreview(
        simulation=Simulation(),
        steps=(CleanupStep(CleanupKind.PACKAGE_CACHE, (CleanupEntry("a.deb", -20),)),),
    )
    assert cleanup_space_text(preview, {}) == "About 0 bytes will be freed"


@pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="xvfb-run is needed")
def test_gtk_ui_handles_narrow_viewport_rtl_and_special_characters(tmp_path):
    script = f"""
import time, gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, GLib, Pango
from pathlib import Path
from karmel.core.model import InstalledItem, FileFacts, Source, CleanupStep, CleanupKind, CleanupEntry, Preview, ProtectedHit, RemovalMode, LeftoverEntry
from karmel.core.protected import MachineFacts
from karmel.preferences import Preferences
from karmel.ui.dialog_pages import clamp_fraction, escape_markup
from karmel.ui.window import MainWindow
from karmel.ui.details_pane import DetailsPane, set_item_icon
from karmel.ui.preview_dialog import PreviewDialog
from karmel.ui.preferences_dialog import PreferencesDialog
from karmel.ui.repair_dialog import RepairDialog
from karmel.core.repair import RepairPreview, RepairSimulation

assert clamp_fraction(-1, 10) == 0.0
assert clamp_fraction(15, 10) == 1.0
assert clamp_fraction(1, 0) == 0.0
assert escape_markup("a & b <c> 'd'") == "a &amp; b &lt;c&gt; 'd'"

Adw.init()
Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)

def descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()

def titled_groups(page):
    return [
        (w.get_title(), w) for w in descendants(page)
        if isinstance(w, Adw.PreferencesGroup) and w.get_title()
    ]

def protected_group(page):
    matches = [w for title, w in titled_groups(page) if title == "Protected Item"]
    assert len(matches) <= 1
    return matches[0] if matches else None

def rows_in(group):
    return [w for w in descendants(group) if isinstance(w, Adw.ActionRow)]

def label_texts(page):
    return [w.get_label() for w in descendants(page) if isinstance(w, Gtk.Label)]

def group_titles(page):
    return [title for title, _w in titled_groups(page)]

def assert_protected_group(page, reasons):
    group = protected_group(page)
    assert group is not None
    assert [row.get_title() for row in rows_in(group)] == reasons
    return group

class FakeBackend:
    source = Source.MANUAL
    def is_available(self): return True
    def list_items(self, *_a):
        return [InstalledItem(
            name="App & <Tool> " + ("X" * 80),
            version="1.0 & <beta>\\nline2",
            source=Source.MANUAL,
            installed_size=-50,
            explicitly_installed=True,
            has_visible_launcher=True,
            description="Line1 & <tag>",
            file_facts=FileFacts("/opt/A&B/<dir>", "root"),
        )]

win = MainWindow(backends=[FakeBackend()], verify_checksums=False)
win.set_default_size(360, 640)
win.present()
ctx = GLib.MainContext.default()
deadline = time.monotonic() + 5
while win._stack.get_visible_child_name() != "list" and time.monotonic() < deadline:
    ctx.iteration(False)
    time.sleep(0.01)

def pump(seconds=0.15):
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)

assert 300 <= win.get_width() <= 400
assert win._split.get_collapsed() is True
assert win._header.cleanup_icon.get_visible() is True
assert win._header.cleanup_label.get_visible() is False

win._search.set_text("App")
win._search.emit("stop-search")
assert win._search.get_text() == ""

prefs = Preferences(Path({str(tmp_path / 'prefs.json')!r}))
pref_d = PreferencesDialog(prefs)
pref_d.present(win)
folder = Path("/tmp/A & <B>")
pref_d.add_folder(folder)
assert pref_d.shown_folders == [str(folder)]
pref_d.close()

item = win._store.get_item(0).item
img = Gtk.Image()
missing_icon_item = InstalledItem("spotify", "1.0", Source.SNAP, 100, True, has_visible_launcher=True, icon="nonexistent-icon-xyz-123")
set_item_icon(img, missing_icon_item)
assert img.get_icon_name() == "application-x-executable"

pd = PreviewDialog(FakeBackend(), item, home=Path({str(tmp_path)!r}), system_root=Path({str(tmp_path)!r}))
pd.present(win)
refused_preview = Preview(
    item=item, mode=RemovalMode.REMOVE,
    orphaned_dependencies=(), kept_dependencies=(), dependent_items=(),
    space_freed=10_000_000,
    protected_hits=(ProtectedHit(item, ("Essential",)),),
)
pd._show(refused_preview)
assert pd._space.get_label() == "Nothing will be removed"
pd._fail(RuntimeError("Error & <details>"))
assert pd._stack.get_visible_child_name() == "error"
pd.close()

rd = RepairDialog()
rd.present(win)
rd._show(RepairPreview(simulation=RepairSimulation()))
assert rd._stack.get_visible_child_name() == "clean"
assert rd._confirm_bar.get_visible() is False
rd.close()

# Details pane: injected fixture MachineFacts only, never host facts or root.
protected_item = InstalledItem(
    "apt", "2.7.14", Source.APT, 2_000_000, True,
    apt_essential=True, apt_priority="required",
)
ordinary_item = InstalledItem("htop", "3.3", Source.APT, 100, True)
snapd_item = InstalledItem("snapd", "2.60", Source.APT, 100, True)
expected_reasons = [
    "Ubuntu marks it as essential: the system cannot run without it.",
    "It is part of the base system that every Ubuntu install needs.",
    "It is the package manager that installs and removes software.",
]
fixture = {{"machine": MachineFacts(), "reads": 0}}
def fixture_reader():
    fixture["reads"] += 1
    return fixture["machine"]

removed = []
details = DetailsPane(on_remove=removed.append, read_machine_facts=fixture_reader)
layout_window = Gtk.Window()
layout_window.set_default_size(360, 640)
layout_window.set_child(details)
layout_window.present()
pump()
assert 300 <= layout_window.get_width() <= 400
assert details.get_direction() == Gtk.TextDirection.RTL

details.show_item(protected_item)
assert fixture["reads"] == 1
pump()
titles = group_titles(details._page)
assert titles[:2] == ["Protected Item", "Overview"], titles
assert titles.index("Protected Item") < titles.index("Overview")
group = assert_protected_group(details._page, expected_reasons)
for row in rows_in(group):
    assert row.get_title_lines() == 0
    reason_labels = [
        lab for lab in descendants(row)
        if isinstance(lab, Gtk.Label) and lab.get_label() == row.get_title()
    ]
    assert reason_labels
    assert all(lab.get_wrap() for lab in reason_labels)
    assert all(lab.get_ellipsize() == Pango.EllipsizeMode.NONE for lab in reason_labels)
    assert [
        img for img in descendants(row)
        if isinstance(img, Gtk.Image) and img.get_icon_name() == "dialog-warning-symbolic"
    ]
assert details._remove_button.get_sensitive() is True
details._remove_button.emit("clicked")
assert removed == [protected_item]

fixture["machine"] = MachineFacts()
details.show_item(ordinary_item)
assert fixture["reads"] == 2
assert protected_group(details._page) is None
titles = group_titles(details._page)
assert "Protected Item" not in titles and "Overview" in titles
texts = [text.lower() for text in label_texts(details._page) if text]
assert not any("not protected" in text or "safe to remove" in text for text in texts)

fixture["machine"] = MachineFacts()
details.show_item(protected_item)
assert fixture["reads"] == 3
assert_protected_group(details._page, expected_reasons)
details.show_item(None)
assert fixture["reads"] == 3
assert details._stack.get_visible_child_name() == "empty"
assert protected_group(details._page) is None

fixture["machine"] = MachineFacts(snaps_installed=True)
details.show_item(snapd_item)
assert fixture["reads"] == 4
assert_protected_group(details._page, [
    "Snap apps are installed here, and they cannot run without it.",
])
fixture["machine"] = MachineFacts(snaps_installed=False)
details.show_item(snapd_item)
assert fixture["reads"] == 5
assert protected_group(details._page) is None
details.show_item(None)
assert fixture["reads"] == 5
assert protected_group(details._page) is None
layout_window.destroy()

win.destroy()
print("HARDENED_OK")
"""
    bus = ["dbus-run-session", "--"] if shutil.which("dbus-run-session") else []
    result = subprocess.run(
        ["xvfb-run", "-a", *bus, sys.executable, "-c", script],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "HARDENED_OK" in result.stdout
    assert "Gtk-WARNING" not in result.stderr
    unexpected_adwaita = [
        line for line in result.stderr.splitlines()
        if "Adwaita-WARNING" in line and "exceeds karmel+ui+window+MainWindow width" not in line
    ]
    assert not unexpected_adwaita, "\n".join(unexpected_adwaita)
