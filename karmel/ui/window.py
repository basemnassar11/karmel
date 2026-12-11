"""The main window: a thin GTK layer over the core inventory."""

from __future__ import annotations

import os
from pathlib import Path

from gi.repository import Adw, Gio, GObject, Gtk

from karmel.backends.apt_health import describe_problem
from karmel.core.browse import SortKey, View, browse, ratings_available
from karmel.backends.checksums import ChecksumCache, default_cache_path
from karmel.core.inventory import Inventory
from karmel.core.model import ChecksumCheck, InstalledItem, Source, TrustRating
from karmel.i18n import _
from karmel.preferences import Preferences
from karmel.ui.background import BackgroundCall
from karmel.ui.checksum_worker import ChecksumWorker
from karmel.ui.details_text import details, sort_label
from karmel.ui.row_text import TRUST_NOTE, describe, unavailable_notice
from karmel.ui.cleanup_dialog import CleanupDialog
from karmel.ui.history_dialog import HistoryDialog
from karmel.ui.preferences_dialog import PreferencesDialog
from karmel.ui.preview_dialog import PreviewDialog
from karmel.ui.repair_dialog import RepairDialog
from karmel.ui.scan_worker import ScanWorker


class ItemObject(GObject.Object):
    """Wraps an InstalledItem so it can live in a Gio.ListStore."""

    def __init__(self, item: InstalledItem):
        super().__init__()
        self.item = item


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, backends, verify_checksums: bool = True, preferences: Preferences | None = None, **kwargs):
        super().__init__(title=_("Karmel"), default_width=720, default_height=640, **kwargs)
        self._backends = backends
        self._verify_checksums = verify_checksums
        self._preferences = preferences
        self._by_source = {b.source: b for b in backends}
        self._worker: ScanWorker | None = None
        self._checker: ChecksumWorker | None = None

        self._inventory = Inventory()
        self._store = Gio.ListStore.new(ItemObject)

        self._show_system = Gtk.ToggleButton(label=_("Show system packages"))
        self._show_system.connect("toggled", lambda _b: self._refresh())
        header = Adw.HeaderBar()
        header.pack_end(self._show_system)
        if preferences is not None:
            prefs_button = Gtk.Button(icon_name="preferences-system-symbolic", tooltip_text=_("Preferences"))
            prefs_button.connect("clicked", lambda _b: PreferencesDialog(
                preferences, on_changed=self._start_scan).present(self))
            header.pack_end(prefs_button)
        history = Gtk.Button(label=_("History"))
        history.connect("clicked", lambda _b: HistoryDialog(on_reinstalled=self._start_scan).present(self))
        header.pack_start(history)
        cleanup = Gtk.Button(label=_("Clean up system"))
        cleanup.connect("clicked", lambda _b: self._open_cleanup())
        header.pack_start(cleanup)

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_scanning_page(), "scanning")
        self._stack.add_named(self._build_list_page(), "list")
        self._stack.add_named(self._build_message_page(), "message")

        self._split = Adw.OverlaySplitView(sidebar_position=Gtk.PackType.END, show_sidebar=False)
        self._split.set_content(self._stack)
        self._split.set_sidebar(self._build_details_pane())

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        self._banner = Adw.Banner()
        view.add_top_bar(self._banner)
        self._repair_banner = Adw.Banner(button_label=_("Run Repair"))  # a broken package system
        self._repair_banner.connect("button-clicked", lambda _b: self._open_repair())
        view.add_top_bar(self._repair_banner)
        view.add_top_bar(self._build_controls())
        view.set_content(self._split)
        self.set_content(view)

        self._start_scan()

    # -- pages ------------------------------------------------------------

    def _build_scanning_page(self) -> Gtk.Widget:
        self._progress = Gtk.ProgressBar(show_text=True, text=_("Scanning installed software…"))
        cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        cancel.connect("clicked", lambda _b: self._worker and self._worker.cancel())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      margin_start=48, margin_end=48)
        box.append(self._progress)
        box.append(cancel)
        return box

    def _build_controls(self) -> Gtk.Widget:
        """Search box, Source and Trust Rating filters, sort order."""
        self._search = Gtk.SearchEntry(hexpand=True, placeholder_text=_("Search name and description"))
        self._search.connect("search-changed", lambda _e: self._refresh())

        self._sources = [None, *Source]
        self._source = self._dropdown([_("All sources"), *(s.label for s in Source)])
        self._ratings = [None, *TrustRating]
        self._trust = self._dropdown([_("Any trust rating"), *(r.label for r in TrustRating)])
        self._trust.set_sensitive(False)  # until the trust engine has rated something
        self._trust.set_tooltip_text(_("Trust ratings are not available yet"))
        self._sorts = list(SortKey)
        self._sort = self._dropdown([sort_label(k) for k in self._sorts])
        self._descending = Gtk.ToggleButton(icon_name="view-sort-descending-symbolic",
                                            tooltip_text=_("Reverse the order"))
        self._descending.connect("toggled", lambda _b: self._refresh())

        bar = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        for widget in (self._search, self._source, self._trust, self._sort, self._descending):
            bar.append(widget)
        return bar

    def _dropdown(self, labels: list[str]) -> Gtk.DropDown:
        dropdown = Gtk.DropDown(model=Gtk.StringList.new(labels))
        dropdown.connect("notify::selected", lambda *_a: self._refresh())
        return dropdown

    def _build_list_page(self) -> Gtk.Widget:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self._selection = Gtk.SingleSelection(model=self._store, autoselect=False, can_unselect=True)
        self._selection.connect("notify::selected-item", lambda *_a: self._show_details())
        listview = Gtk.ListView(model=self._selection, factory=factory)
        listview.connect("activate", self._on_row_activated)
        return Gtk.ScrolledWindow(child=listview, vexpand=True)

    def _build_details_pane(self) -> Gtk.Widget:
        self._icon = Gtk.Image(pixel_size=64, margin_top=12)
        self._facts = Gtk.Grid(row_spacing=8, column_spacing=12, margin_start=12, margin_end=12, margin_bottom=12)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=280)
        box.append(self._icon)
        box.append(self._facts)
        note = Gtk.Label(label=TRUST_NOTE, xalign=0, wrap=True, margin_start=12, margin_end=12,
                         margin_bottom=12)
        note.add_css_class("dim-label")
        box.append(note)
        return Gtk.ScrolledWindow(child=box)

    def _build_message_page(self) -> Gtk.Widget:
        self._message = Adw.StatusPage()
        again = Gtk.Button(label=_("Scan again"), halign=Gtk.Align.CENTER)
        again.add_css_class("suggested-action")
        again.connect("clicked", lambda _b: self._start_scan())
        self._message.set_child(again)
        return self._message

    # -- rows: start/end alignment only, so the layout mirrors in RTL --------

    def _setup_row(self, _factory, list_item):
        title = Gtk.Label(xalign=0, halign=Gtk.Align.START, hexpand=True)
        title.add_css_class("heading")
        subtitle = Gtk.Label(xalign=0, halign=Gtk.Align.START, hexpand=True)
        subtitle.add_css_class("dim-label")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        text.append(title)
        text.append(subtitle)
        trust = Gtk.Label(halign=Gtk.Align.END)
        size = Gtk.Label(halign=Gtk.Align.END)
        size.add_css_class("dim-label")
        row = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        row.append(text)
        row.append(trust)
        row.append(size)
        list_item.set_child(row)

    def _bind_row(self, _factory, list_item):
        row = list_item.get_child()
        text, size = row.get_first_child(), row.get_last_child()
        trust = text.get_next_sibling()
        title, subtitle = text.get_first_child(), text.get_last_child()
        described = describe(list_item.get_item().item)
        title.set_label(described.title)
        subtitle.set_label(described.subtitle)
        trust.set_label(described.trust)
        size.set_label(described.size)

    # -- browsing ---------------------------------------------------------

    def _view(self) -> View:
        return View(
            text=self._search.get_text(),
            source=self._sources[self._source.get_selected()],
            trust=self._ratings[self._trust.get_selected()],
            sort=self._sorts[self._sort.get_selected()],
            descending=self._descending.get_active(),
        )

    def _refresh(self) -> None:
        items = browse(self._inventory.visible(self._show_system.get_active()), self._view())
        self._store.splice(0, self._store.get_n_items(), [ItemObject(i) for i in items])

    def _show_details(self) -> None:
        selected = self._selection.get_selected_item()
        self._split.set_show_sidebar(selected is not None)
        if selected is None:
            return
        item = selected.item
        if os.path.isfile(item.icon):  # a file path; snapd's "/v2/icons/..." is not one
            self._icon.set_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(item.icon)))
        else:
            self._icon.set_from_icon_name(
                item.icon if item.icon and not item.icon.startswith("/") else "application-x-executable")
        while child := self._facts.get_first_child():
            self._facts.remove(child)
        for row, (label, value) in enumerate(details(item)):
            name = Gtk.Label(label=label, xalign=0, yalign=0, halign=Gtk.Align.START)
            name.add_css_class("dim-label")
            text = Gtk.Label(label=value, xalign=0, hexpand=True, wrap=True, selectable=True)
            self._facts.attach(name, 0, row, 1, 1)
            self._facts.attach(text, 1, row, 1, 1)

    def _on_row_activated(self, _listview, position: int) -> None:
        """Open the Removal Preview for the clicked item."""
        item = self._store.get_item(position).item
        backend = self._by_source.get(item.source)
        if backend:
            PreviewDialog(backend, item, self._inventory.items, on_removed=self._start_scan,
                          on_repair=self._open_repair).present(self)

    def _open_cleanup(self) -> None:
        CleanupDialog(self._by_source, on_cleaned=self._start_scan).present(self)

    def _open_repair(self) -> None:
        RepairDialog(on_repaired=self._start_scan).present(self)

    # -- scanning -----------------------------------------------------------

    def _start_scan(self) -> None:
        if self._checker:
            self._checker.cancel()
        self._progress.set_fraction(0)
        self._stack.set_visible_child_name("scanning")
        self._worker = ScanWorker(
            self._backends,
            on_progress=self._on_progress,
            on_done=self._on_done,
            on_cancelled=lambda: self._show_message(_("Scan cancelled"), _("The list may be incomplete.")),
            on_failed=lambda e: self._show_message(_("Scan failed"), str(e)),
        )
        self._worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self._progress.set_fraction(done / total if total else 1)

    def _on_done(self, inventory: Inventory) -> None:
        self._inventory = inventory
        rated = ratings_available(inventory.items)
        self._trust.set_sensitive(rated)
        self._trust.set_tooltip_text(None if rated else _("Trust ratings are not available yet"))
        self._refresh()
        notice = unavailable_notice(inventory.unavailable)
        self._banner.set_title(notice)
        self._banner.set_revealed(bool(notice))
        self._stack.set_visible_child_name("list")
        # A scan that finds an interrupted or broken package system offers Repair.
        BackgroundCall(lambda: describe_problem("/"), on_done=self._on_health,
                       on_failed=lambda _e: None).start()
        if self._verify_checksums:
            self._checker = ChecksumWorker(
                Path("/"), inventory.items, ChecksumCache(default_cache_path()),
                on_done=self._on_checked)
            self._checker.start()

    def _on_health(self, problem: str) -> None:
        self._repair_banner.set_title(problem)
        self._repair_banner.set_revealed(bool(problem))

    def _on_checked(self, results: dict[str, ChecksumCheck]) -> None:
        self._inventory.apply_checksums(results)
        selected = self._selection.get_selected_item()
        self._refresh()
        if selected is not None:  # the refresh rebuilt the list: keep the open item selected
            for position, row in enumerate(self._store):
                if (row.item.source, row.item.name) == (selected.item.source, selected.item.name):
                    self._selection.set_selected(position)
                    break

    def _show_message(self, title: str, description: str) -> None:
        self._message.set_title(title)
        self._message.set_description(description)
        self._stack.set_visible_child_name("message")
