"""The History screen: every Operation on this machine, newest first. A thin GTK layer."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gtk

from karmel.history import HISTORY_PATH, read_history
from karmel.i18n import _
from karmel.ui.history_text import EMPTY_TEXT, describe_entry


class HistoryDialog(Adw.Dialog):
    def __init__(self, path: Path = HISTORY_PATH):
        super().__init__(title=_("History"), content_width=520, content_height=560)
        # ponytail: read on the main thread; a worker if a History ever grows to megabytes.
        entries = list(reversed(read_history(path)))

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        if not entries:
            view.set_content(Adw.StatusPage(title=_("No History"), description=EMPTY_TEXT,
                                            icon_name="document-open-recent-symbolic"))
        else:
            group = Adw.PreferencesGroup(margin_top=12, margin_bottom=12,
                                         margin_start=12, margin_end=12)
            for entry in entries:
                text = describe_entry(entry)
                row = Adw.ExpanderRow(title=text.title,
                                      subtitle=f"{text.subtitle}\n{text.status}")
                for line in text.details:
                    row.add_row(Adw.ActionRow(title=line, title_lines=0))
                group.add(row)
            view.set_content(Gtk.ScrolledWindow(child=group))
        self.set_child(view)
