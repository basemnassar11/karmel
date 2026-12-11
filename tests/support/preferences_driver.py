"""Drive the Preferences dialog in a real GTK process (run under xvfb by tests/ui/test_preferences_dialog.py).

Usage: python -m tests.support.preferences_driver <preferences file> <folder to add>
Prints the folders the dialog shows after adding the folder, then after removing it, and how often it asked
for a rescan.
"""

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from karmel.preferences import Preferences
from karmel.ui.preferences_dialog import PreferencesDialog

prefs_file, folder = sys.argv[1], Path(sys.argv[2])


def activate(app):
    window = Adw.ApplicationWindow(application=app)
    window.present()
    rescans = []
    dialog = PreferencesDialog(Preferences(prefs_file), on_changed=lambda: rescans.append(True))
    dialog.present(window)
    dialog.add_folder(folder)
    print("ADDED", dialog.shown_folders, len(rescans))
    dialog.remove_folder(folder)
    print("REMOVED", dialog.shown_folders, len(rescans))
    GLib.idle_add(app.quit)


app = Adw.Application(application_id="io.github.basemnassar11.KarmelPrefsTest", flags=0)
app.connect("activate", activate)
app.run([])
