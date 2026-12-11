"""Application entry point."""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib  # noqa: E402

from karmel.backends.appimage import AppImageBackend  # noqa: E402
from karmel.backends.apt import AptBackend  # noqa: E402
from karmel.backends.flatpak import FlatpakBackend  # noqa: E402
from karmel.backends.manual import ManualInstallBackend  # noqa: E402
from karmel.backends.snap import SnapBackend  # noqa: E402
from karmel.i18n import _  # noqa: E402
from karmel.preferences import Preferences  # noqa: E402
from karmel.ui.window import MainWindow  # noqa: E402

APP_ID = "io.github.basemnassar11.Karmel"


class KarmelApp(Adw.Application):
    def __init__(self, smoke_test: bool = False):
        # Smoke runs must not fight over the app ID on a shared session bus.
        flags = Gio.ApplicationFlags.NON_UNIQUE if smoke_test else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id=APP_ID, flags=flags)
        self._smoke_test = smoke_test
        GLib.set_application_name(_("Karmel"))

    def do_activate(self):
        if not self._smoke_test and (existing := self.get_active_window()) is not None:
            existing.present()
            return
        prefs = Preferences()
        backends = [
            AptBackend(),
            SnapBackend(),
            FlatpakBackend(),
            AppImageBackend(extra_folders=lambda: prefs.appimage_folders),
            ManualInstallBackend(),
        ]
        window = MainWindow(application=self, backends=backends,
                            verify_checksums=not self._smoke_test, preferences=prefs)
        if self._smoke_test:
            # Startup smoke test: report once the window is on screen, then quit.
            window.connect("map", self._smoke_quit)
        window.present()

    def _smoke_quit(self, window):
        print("karmel: window shown", flush=True)
        GLib.idle_add(self.quit)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    smoke_test = "--smoke-test" in argv
    argv = [a for a in argv if a != "--smoke-test"]
    return KarmelApp(smoke_test).run(argv)
