"""Selection Mode state, change notifier, and bottom action bar for the main window."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from gi.repository import GObject, Gtk

from karmel.core.model import InstalledItem, Source
from karmel.i18n import _
from karmel.ui.dialog_pages import set_accessible_label


def item_key(item: InstalledItem) -> tuple[Source, str, str, str]:
    return (
        item.source,
        item.name,
        item.file_facts.path if item.file_facts else "",
        item.flatpak.ref if item.flatpak else "",
    )


class SelectionNotifier(GObject.Object):
    """Notifies realized Gtk.ListView rows when Selection Mode or checked items change."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}


@dataclass
class SelectionState:
    active: bool = False
    keys: set[tuple[Source, str, str, str]] = field(default_factory=set)

    def toggle(self, item: InstalledItem) -> None:
        key = item_key(item)
        (self.keys.remove if key in self.keys else self.keys.add)(key)

    def is_selected(self, item: InstalledItem) -> bool:
        return item_key(item) in self.keys


@dataclass(frozen=True)
class SelectionBarWidgets:
    bar: Gtk.ActionBar
    count_label: Gtk.Label
    select_all_btn: Gtk.Button
    clear_btn: Gtk.Button
    remove_btn: Gtk.Button


def build_selection_bar(
    *,
    on_select_all: Callable[[], None],
    on_clear: Callable[[], None],
    on_remove: Callable[[], None],
) -> SelectionBarWidgets:
    """Build the bottom action bar revealed while Selection Mode is active."""
    count_label = Gtk.Label(label=_("0 selected"), margin_start=6)
    count_label.add_css_class("heading")
    count_label.add_css_class("numeric")

    select_all = Gtk.Button(label=_("Select All"))
    select_all.connect("clicked", lambda _b: on_select_all())

    clear = Gtk.Button(label=_("Clear"), sensitive=False)
    clear.connect("clicked", lambda _b: on_clear())

    remove = Gtk.Button(label=_("Remove…"), sensitive=False)
    remove.add_css_class("destructive-action")
    remove.connect("clicked", lambda _b: on_remove())
    set_accessible_label(remove, _("Remove selected items"))

    bar = Gtk.ActionBar(revealed=False)
    bar.pack_start(count_label)
    bar.pack_end(remove)
    bar.pack_end(clear)
    bar.pack_end(select_all)
    return SelectionBarWidgets(
        bar=bar,
        count_label=count_label,
        select_all_btn=select_all,
        clear_btn=clear,
        remove_btn=remove,
    )


def update_selection_bar(widgets: SelectionBarWidgets, count: int) -> None:
    widgets.count_label.set_label(_("{n} selected").format(n=count))
    widgets.clear_btn.set_sensitive(count > 0)
    widgets.remove_btn.set_sensitive(count > 0)


class SelectionController:
    """Coordinates Selection Mode state, the bottom bar, list view, and Details summary."""

    def __init__(
        self,
        *,
        state: SelectionState,
        notifier: SelectionNotifier,
        toggle: Gtk.ToggleButton,
        listview: Gtk.ListView,
        selection: Gtk.SingleSelection,
        store,
        bar: SelectionBarWidgets,
        details,
        all_items: Callable[[], list[InstalledItem]],
        on_show_details: Callable[[], None],
        on_open_batch: Callable[[], None],
    ):
        self.state = state
        self.notifier = notifier
        self.toggle = toggle
        self.listview = listview
        self.selection = selection
        self.store = store
        self.bar = bar
        self.details = details
        self._all_items = all_items
        self._on_show_details = on_show_details
        self._on_open_batch = on_open_batch

    def selected_items(self) -> list[InstalledItem]:
        by_key = {item_key(i): i for i in self._all_items()}
        return [by_key[k] for k in self.state.keys if k in by_key]

    def sync(self) -> None:
        selected = self.selected_items()
        update_selection_bar(self.bar, len(selected))
        self.notifier.emit("changed")
        if self.state.active:
            self.details.show_selection(selected, self._on_open_batch)

    def set_mode(self, active: bool) -> None:
        if self.state.active == active:
            return
        self.state.active = active
        if self.toggle.get_active() != active:
            self.toggle.set_active(active)
        self.listview.set_single_click_activate(active)
        self.bar.bar.set_revealed(active)
        if active:
            self.selection.unselect_all()
            self.sync()
        else:
            self.state.keys.clear()
            update_selection_bar(self.bar, 0)
            self.notifier.emit("changed")
            self._on_show_details()

    def select_all_visible(self) -> None:
        if not self.state.active:
            return
        for row in self.store:
            self.state.keys.add(item_key(row.item))
        self.sync()

    def clear(self) -> None:
        self.state.keys.clear()
        self.sync()


def attach_window_shortcuts(
    widget: Gtk.Widget,
    *,
    on_focus_search: Callable[[], bool],
    on_rescan: Callable[[], bool],
    on_select_all: Callable[[], bool],
    on_escape: Callable[[], bool],
) -> None:
    """Attach main window keyboard shortcuts (search, rescan, select all, exit selection)."""
    ctrl = Gtk.ShortcutController(scope=Gtk.ShortcutScope.LOCAL)
    for trigger, cb in (
        ("<Control>f", on_focus_search),
        ("F5|<Control>r", on_rescan),
        ("<Control>a", on_select_all),
        ("Escape", on_escape),
    ):
        ctrl.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string(trigger),
            Gtk.CallbackAction.new(lambda *_a, fn=cb: fn()),
        ))
    widget.add_controller(ctrl)
