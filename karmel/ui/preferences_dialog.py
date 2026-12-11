"""The Preferences screen: the extra folders Karmel scans for AppImages. A thin GTK layer over
karmel.preferences, which saves on every change."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from karmel.i18n import _
from karmel.preferences import Preferences
from karmel.ui.dialog_pages import plain_action_row, set_accessible_label


class PreferencesDialog(Adw.Dialog):
    def __init__(self, preferences: Preferences, on_changed: Callable[[], None] = lambda: None):
        super().__init__(title=_("Preferences"), content_width=480, content_height=420)
        self._prefs = preferences
        self._on_changed = on_changed  # the list of software is stale: scan again
        self._rows: list[Adw.ActionRow] = []
        self._empty_row: Adw.ActionRow | None = None

        self._group = Adw.PreferencesGroup(
            title=GLib.markup_escape_text(_("AppImage folders")),
            description=GLib.markup_escape_text(_(
                "Karmel always looks in your home folder's usual places. "
                "Add other folders to scan too."
            )),
        )
        add = Gtk.Button(valign=Gtk.Align.CENTER, margin_start=12)
        add_box = Gtk.Box(spacing=6)
        add_box.append(Gtk.Image(icon_name="list-add-symbolic"))
        add_box.append(Gtk.Label(label=_("Add folder…")))
        add.set_child(add_box)
        add.connect("clicked", lambda _b: self._choose_folder())
        self._group.set_header_suffix(add)
        self._fill()

        page = Adw.PreferencesPage()
        page.add(self._group)

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Preferences")))

        self._error_banner = Adw.Banner()
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.add_top_bar(self._error_banner)
        view.set_content(page)
        self.set_child(view)

    def add_folder(self, folder: Path) -> None:
        before = self._prefs.appimage_folders
        try:
            self._prefs.add_appimage_folder(folder)
        except OSError as error:
            self._show_save_error(error)
            return
        self._error_banner.set_revealed(False)
        if self._prefs.appimage_folders != before:
            self._changed()

    def remove_folder(self, folder: Path) -> None:
        before = self._prefs.appimage_folders
        try:
            self._prefs.remove_appimage_folder(folder)
        except OSError as error:
            self._show_save_error(error)
            return
        self._error_banner.set_revealed(False)
        if self._prefs.appimage_folders != before:
            self._changed()

    def _show_save_error(self, error: OSError) -> None:
        self._error_banner.set_title(_("Could not save preferences: {error}").format(error=error))
        self._error_banner.set_revealed(True)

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
        if self._empty_row is not None:
            self._group.remove(self._empty_row)
            self._empty_row = None

        folders = self._prefs.appimage_folders
        if not folders:
            empty = plain_action_row(_("No extra folders added"))
            empty.add_css_class("dim-label")
            self._group.add(empty)
            self._empty_row = empty
            return

        for folder in folders:
            row = plain_action_row(str(folder), title_lines=0)
            tip = _("Stop scanning {folder}").format(folder=folder)
            remove = Gtk.Button(
                icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER,
                tooltip_text=tip,
            )
            remove.add_css_class("flat")
            set_accessible_label(remove, tip)
            remove.connect("clicked", lambda _b, f=folder: self.remove_folder(f))
            row.add_suffix(remove)
            self._group.add(row)
            self._rows.append(row)

    def _choose_folder(self) -> None:
        root = self.get_root()
        if root is None:
            return
        chooser = Gtk.FileDialog(title=_("Add an AppImage folder"))

        def chosen(dialog, result) -> None:
            try:
                folder = dialog.select_folder_finish(result)
            except Exception:  # dismissed
                return
            if folder and folder.get_path():
                self.add_folder(Path(folder.get_path()))

        chooser.select_folder(root, None, chosen)
