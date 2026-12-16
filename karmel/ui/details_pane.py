"""The Details sidebar pane: inspects one Installed Item and opens its Removal Preview."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from karmel.core.model import InstalledItem
from karmel.core.protected import MachineFacts
from karmel.i18n import _
from karmel.machine_facts import read_machine_facts
from karmel.ui.details_text import overview_facts, protected_reasons, selection_summary
from karmel.ui.dialog_pages import plain_action_row, set_accessible_label
from karmel.ui.row_text import (
    TRUST_NOTE, details as trust_details, format_size, item_fallback_icon, trust_icon,
)


def set_item_icon(image: Gtk.Image, item: InstalledItem) -> None:
    """Populate a Gtk.Image from the item's file path, themed icon name, or Source fallback."""
    if item.icon and os.path.isfile(item.icon):  # snapd's "/v2/icons/..." is not a local file
        image.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(item.icon)))
        return
    if item.icon and not item.icon.startswith("/"):
        display = Gdk.Display.get_default()
        if display is None or Gtk.IconTheme.get_for_display(display).has_icon(item.icon):
            image.set_from_icon_name(item.icon)
            return
    image.set_from_icon_name(item_fallback_icon(item))


class DetailsPane(Adw.Bin):
    """End-aligned workbench pane showing an Installed Item's facts, Evidence, and Remove trigger."""

    def __init__(self, on_remove: Callable[[InstalledItem], None],
                 read_facts: Callable[[], MachineFacts] | None = None):
        super().__init__()
        self._item: InstalledItem | None = None
        self._on_remove = on_remove
        self._read_facts = read_facts
        self._shown_groups: list[Adw.PreferencesGroup] = []

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Details")))

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_empty_page(), "empty")
        self._stack.add_named(self._build_details_page(), "details")
        self._stack.add_named(self._build_selection_page(), "selection")
        self._stack.set_visible_child_name("empty")

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self._stack)
        self.set_child(view)

    def _build_empty_page(self) -> Gtk.Widget:
        page = Adw.StatusPage(
            icon_name="package-x-generic-symbolic",
            title=_("Select an Item"),
            description=_(
                "Choose any installed item from the list to inspect its source, "
                "trust evidence, and removal options."
            ),
        )
        page.add_css_class("compact")
        return page

    def _build_details_page(self) -> Gtk.Widget:
        self._icon = Gtk.Image(pixel_size=48, valign=Gtk.Align.CENTER)
        self._item_name = Gtk.Label(
            halign=Gtk.Align.START, wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            natural_wrap_mode=Gtk.NaturalWrapMode.NONE,
        )
        self._item_name.add_css_class("title-3")
        self._item_sub = Gtk.Label(
            halign=Gtk.Align.START, wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            natural_wrap_mode=Gtk.NaturalWrapMode.NONE,
        )
        self._item_sub.add_css_class("dim-label")
        self._item_sub.add_css_class("caption")

        title_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=2,
            hexpand=True, valign=Gtk.Align.CENTER,
        )
        title_box.append(self._item_name)
        title_box.append(self._item_sub)

        identity = Gtk.Box(spacing=12)
        identity.append(self._icon)
        identity.append(title_box)

        self._remove_button = Gtk.Button(halign=Gtk.Align.START, margin_start=60)
        self._remove_button.add_css_class("pill")
        button_box = Gtk.Box(spacing=6)
        button_box.append(Gtk.Image(icon_name="user-trash-symbolic"))
        button_box.append(Gtk.Label(label=_("Remove…")))
        self._remove_button.set_child(button_box)
        self._remove_button.connect("clicked", lambda _b: self._item and self._on_remove(self._item))

        hero = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=10,
            margin_top=12, margin_bottom=12, margin_start=12, margin_end=12,
        )
        hero.append(identity)
        hero.append(self._remove_button)

        hero_group = Adw.PreferencesGroup()
        hero_group.add(Gtk.ListBoxRow(child=hero, activatable=False, selectable=False))

        self._page = Adw.PreferencesPage()
        self._page.add(hero_group)
        return self._page

    def _build_selection_page(self) -> Gtk.Widget:
        self._sel_title = Gtk.Label(halign=Gtk.Align.START, wrap=True)
        self._sel_title.add_css_class("title-3")
        self._sel_sub = Gtk.Label(halign=Gtk.Align.START, wrap=True)
        self._sel_sub.add_css_class("dim-label")
        self._sel_sub.add_css_class("caption")
        self._sel_remove_cb: Callable[[], None] = lambda: None
        self._sel_remove_btn = Gtk.Button(label=_("Remove…"), halign=Gtk.Align.START)
        self._sel_remove_btn.add_css_class("pill")
        self._sel_remove_btn.connect("clicked", lambda _b: self._sel_remove_cb())

        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                       margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        hero.append(self._sel_title)
        hero.append(self._sel_sub)
        hero.append(self._sel_remove_btn)
        hero_group = Adw.PreferencesGroup()
        hero_group.add(Gtk.ListBoxRow(child=hero, activatable=False, selectable=False))

        self._sel_sources = Adw.PreferencesGroup(title=GLib.markup_escape_text(_("By source")))
        self._sel_source_rows: list[Adw.ActionRow] = []
        self._sel_page = Adw.PreferencesPage()
        self._sel_page.add(hero_group)
        self._sel_page.add(self._sel_sources)
        return self._sel_page

    def show_selection(self, items: Sequence[InstalledItem], on_remove: Callable[[], None]) -> None:
        """Show the Selection Mode summary (count, total size, per-Source breakdown, Remove trigger)."""
        self._sel_remove_cb = on_remove
        summary = selection_summary(items)
        self._sel_title.set_label(summary.title)
        self._sel_sub.set_label(summary.subtitle)
        self._sel_remove_btn.set_sensitive(bool(items))
        for row in self._sel_source_rows:
            self._sel_sources.remove(row)
        self._sel_source_rows = []
        for src_label, count_label in summary.by_source:
            row = plain_action_row(src_label, count_label)
            self._sel_sources.add(row)
            self._sel_source_rows.append(row)
        self._sel_sources.set_visible(bool(summary.by_source))
        self._stack.set_visible_child_name("selection")

    def show_item(self, item: InstalledItem | None,
                  machine: MachineFacts | None = None) -> None:
        self._item = item
        if item is None:
            for group in self._shown_groups:
                self._page.remove(group)
            self._shown_groups = []
            self._stack.set_visible_child_name("empty")
            return

        facts = machine if machine is not None else (self._read_facts or read_machine_facts)()
        set_item_icon(self._icon, item)
        label = item.display_label
        self._item_name.set_label(label)
        self._item_sub.set_label(f"{format_size(item.installed_size)} · {item.source.label}")
        set_accessible_label(self._remove_button, _("Remove {name}").format(name=label))

        for group in self._shown_groups:
            self._page.remove(group)
        self._shown_groups = []

        reasons = protected_reasons(item, facts)
        if reasons:
            protected_group = Adw.PreferencesGroup(
                title=GLib.markup_escape_text(_("Protected Item")),
            )
            set_accessible_label(protected_group, _("Protected Item"))
            for reason in reasons:
                row = plain_action_row(reason, title_lines=0)
                row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", valign=Gtk.Align.CENTER))
                set_accessible_label(row, reason)
                protected_group.add(row)
            self._page.add(protected_group)
            self._shown_groups.append(protected_group)

        overview = Adw.PreferencesGroup(title=GLib.markup_escape_text(_("Overview")))
        for label, value in overview_facts(item):
            row = plain_action_row(label, value, subtitle_selectable=True, subtitle_lines=0)
            row.add_css_class("property")
            overview.add(row)
        self._page.add(overview)
        self._shown_groups.append(overview)

        trust = trust_details(item)
        trust_group = Adw.PreferencesGroup(title=GLib.markup_escape_text(_("Trust & Evidence")))
        rating_row = plain_action_row(
            _("Trust Rating"), trust.rating, subtitle_selectable=True, subtitle_lines=0,
        )
        rating_row.add_css_class("property")
        rating_row.add_prefix(Gtk.Image(icon_name=trust_icon(trust.level), valign=Gtk.Align.CENTER))
        trust_group.add(rating_row)

        for line in trust.evidence:
            ev_row = plain_action_row(line, title_lines=0)
            ev_row.add_prefix(Gtk.Image(icon_name="info-outline-symbolic", valign=Gtk.Align.CENTER))
            trust_group.add(ev_row)

        self._page.add(trust_group)
        self._shown_groups.append(trust_group)

        note_group = Adw.PreferencesGroup(description=GLib.markup_escape_text(TRUST_NOTE))
        self._page.add(note_group)
        self._shown_groups.append(note_group)
        if hasattr(self._page, "scroll_to_top"):
            self._page.scroll_to_top()
        self._stack.set_visible_child_name("details")
