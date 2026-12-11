"""The History screen: every Operation on this machine, newest first. A thin GTK layer."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from karmel.history import HISTORY_PATH, HistoryEntry, read_history
from karmel.i18n import _
from karmel.ui.history_text import EMPTY_TEXT, describe_entry
from karmel.ui.reinstall_dialog import ReinstallDialog


class HistoryDialog(Adw.Dialog):
    def __init__(self, path: Path = HISTORY_PATH, on_reinstalled: Callable[[], None] = lambda: None):
        super().__init__(title=_("History"), content_width=540, content_height=580)
        self._on_reinstalled = on_reinstalled
        # ponytail: read on the main thread; a worker if a History ever grows to megabytes.
        entries = list(reversed(read_history(path)))

        subtitle = _("{n} operations").format(n=len(entries)) if entries else ""
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("History"), subtitle=subtitle))

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        if not entries:
            view.set_content(Adw.StatusPage(
                title=_("No History"),
                description=EMPTY_TEXT,
                icon_name="document-open-recent-symbolic",
            ))
        else:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup()
            for entry in entries:
                text = describe_entry(entry)
                row = Adw.ExpanderRow(
                    title=GLib.markup_escape_text(text.title),
                    subtitle=GLib.markup_escape_text(f"{text.subtitle}\n{text.status}"),
                    title_lines=0,
                    subtitle_lines=0,
                )
                for line in text.details:
                    row.add_row(Adw.ActionRow(title=GLib.markup_escape_text(line), title_lines=0))
                if text.reinstallable:
                    button = Gtk.Button(label=_("Reinstall…"), valign=Gtk.Align.CENTER)
                    button.connect("clicked", self._reinstall, entry)
                    row.add_suffix(button)
                group.add(row)
            page.add(group)
            view.set_content(page)
        self.set_child(view)

    def _reinstall(self, _button, entry: HistoryEntry) -> None:
        ReinstallDialog(entry, on_reinstalled=self._on_reinstalled).present(self)
