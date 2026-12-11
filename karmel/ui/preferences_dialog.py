"""The Preferences screen: the extra folders Karmel scans for AppImages. A thin GTK layer over
karmel.preferences, which saves on every change."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gio, Gtk

from karmel.i18n import _
from karmel.preferences import Preferences


class PreferencesDialog(Adw.Dialog):
    def __init__(self, preferences: Preferences, on_changed: Callable[[], None] = lambda: None):
        super().__init__(title=_("Preferences"), content_width=480, content_height=420)
        self._prefs = preferences
        self._on_changed = on_changed  # the list of software is stale: scan again
        self._rows: list[Adw.ActionRow] = []

        self._group = Adw.PreferencesGroup(
            title=_("AppImage folders"), margin_top=12, margin_bottom=12, margin_start=12, margin_end=12,
            description=_("Karmel always looks in your home folder's usual places. Add other folders to scan too."))
        add = Gtk.Button(label=_("Add folder…"), valign=Gtk.Align.CENTER)
        add.connect("clicked", lambda _b: self._choose_folder())
        self._group.set_header_suffix(add)
        self._fill()

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(Gtk.ScrolledWindow(child=self._group))
        self.set_child(view)

    def add_folder(self, folder: Path) -> None:
        self._prefs.add_appimage_folder(folder)
        self._changed()

    def remove_folder(self, folder: Path) -> None:
        self._prefs.remove_appimage_folder(folder)
        self._changed()

    @property
    def shown_folders(self) -> list[str]:
        return [row.get_title() for row in self._rows]

    def _changed(self) -> None:
        self._fill()
        self._on_changed()

    def _fill(self) -> None:
        for row in self._rows:
            self._group.remove(row)
        self._rows = []
        for folder in self._prefs.appimage_folders:
            row = Adw.ActionRow(title=str(folder))
            remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text=_("Stop scanning this folder"))
            remove.add_css_class("flat")
            remove.connect("clicked", lambda _b, f=folder: self.remove_folder(f))
            row.add_suffix(remove)
            self._group.add(row)
            self._rows.append(row)

    def _choose_folder(self) -> None:
        chooser = Gtk.FileDialog(title=_("Add an AppImage folder"))

        def chosen(dialog, result) -> None:
            try:
                folder = dialog.select_folder_finish(result)
            except Exception:  # dismissed
                return
            if folder and folder.get_path():
                self.add_folder(Path(folder.get_path()))

        chooser.select_folder(self.get_root(), None, chosen)
