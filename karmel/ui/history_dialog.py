"""The History screen: every Operation on this machine, newest first. A thin GTK layer."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gtk

from karmel.core.reinstall import entry_for_item
from karmel.history import HISTORY_PATH, HistoryEntry, read_history
from karmel.i18n import _
from karmel.ui.dialog_pages import plain_action_row, plain_expander_row, set_accessible_label
from karmel.ui.history_text import EMPTY_TEXT, describe_entry, describe_entry_items
from karmel.ui.reinstall_dialog import ReinstallDialog


class HistoryDialog(Adw.Dialog):
    def __init__(self, path: Path = HISTORY_PATH, on_reinstalled: Callable[[], None] = lambda: None):
        super().__init__(title=_("History"), content_width=540, content_height=580)
        self._path = path
        self._on_reinstalled = on_reinstalled

        self._title = Adw.WindowTitle(title=_("History"))
        header = Adw.HeaderBar()
        header.set_title_widget(self._title)

        self._view = Adw.ToolbarView()
        self._view.add_top_bar(header)
        self.set_child(self._view)
        self._reload()

    def _reload(self) -> None:
        # ponytail: read on the main thread; a worker if a History ever grows to megabytes.
        entries = list(reversed(read_history(self._path)))
        self._title.set_subtitle(_("{n} operations").format(n=len(entries)) if entries else "")
        if not entries:
            self._view.set_content(Adw.StatusPage(
                title=_("No History"),
                description=EMPTY_TEXT,
                icon_name="document-open-recent-symbolic",
            ))
            return

        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        for entry in entries:
            text = describe_entry(entry)
            row = plain_expander_row(
                text.title, f"{text.subtitle}\n{text.status}",
                title_lines=0, subtitle_lines=0,
            )
            for line in text.details:
                row.add_row(plain_action_row(line, title_lines=0))
            for sub in describe_entry_items(entry):
                sub_sub = sub.source_label if sub.reinstallable else f"{sub.source_label} · {sub.blocked_reason}"
                sub_row = plain_action_row(sub.label, sub_sub, title_lines=0, subtitle_lines=0)
                if sub.reinstallable:
                    btn = Gtk.Button(label=_("Reinstall…"), valign=Gtk.Align.CENTER)
                    set_accessible_label(btn, _("Reinstall {name}").format(name=sub.label))
                    btn.connect("clicked", self._reinstall, entry_for_item(entry, sub.item))
                    sub_row.add_suffix(btn)
                row.add_row(sub_row)
            if text.reinstallable:
                button = Gtk.Button(label=_("Reinstall…"), valign=Gtk.Align.CENTER)
                items_label = ", ".join(entry.items) or _("Unknown item")
                set_accessible_label(button, _("Reinstall {name}").format(name=items_label))
                button.connect("clicked", self._reinstall, entry)
                row.add_suffix(button)
            group.add(row)
        page.add(group)
        self._view.set_content(page)

    def _after_reinstall(self) -> None:
        self._reload()
        self._on_reinstalled()

    def _reinstall(self, _button, entry: HistoryEntry) -> None:
        ReinstallDialog(entry, on_reinstalled=self._after_reinstall).present(self)
