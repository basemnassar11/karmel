"""The main window: a thin GTK layer over the core inventory."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from karmel.backends.apt_health import describe_problem
from karmel.backends.checksums import ChecksumCache, default_cache_path
from karmel.core.browse import SortKey, View, browse, ratings_available
from karmel.core.inventory import Inventory
from karmel.core.model import ChecksumCheck, InstalledItem, Source, TrustRating
from karmel.i18n import _
from karmel.preferences import Preferences
from karmel.ui.background import BackgroundCall
from karmel.ui.checksum_worker import ChecksumWorker
from karmel.ui.cleanup_dialog import CleanupDialog
from karmel.ui.details_pane import DetailsPane
from karmel.ui.details_text import sort_label
from karmel.ui.history_dialog import HistoryDialog
from karmel.ui.inventory_row import build_row_factory
from karmel.ui.preferences_dialog import PreferencesDialog
from karmel.ui.preview_dialog import PreviewDialog
from karmel.ui.repair_dialog import RepairDialog
from karmel.ui.row_text import count_summary, unavailable_notice
from karmel.ui.scan_worker import ScanWorker


class ItemObject(GObject.Object):
    """Wraps an InstalledItem so it can live in a Gio.ListStore."""

    def __init__(self, item: InstalledItem):
        super().__init__()
        self.item = item


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, backends, verify_checksums: bool = True, preferences: Preferences | None = None, **kwargs):
        super().__init__(
            title=_("Karmel"),
            default_width=1040,
            default_height=680,
            width_request=360,
            height_request=480,
            **kwargs,
        )
        self._backends = backends
        self._verify_checksums = verify_checksums
        self._preferences = preferences
        self._by_source = {b.source: b for b in backends}
        self._worker: ScanWorker | None = None
        self._checker: ChecksumWorker | None = None
        self._show_system_packages = False
        self._checking_checksums = False

        self._inventory = Inventory()
        self._store = Gio.ListStore.new(ItemObject)

        self._register_actions()
        self._register_shortcuts()

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_scanning_page(), "scanning")
        self._stack.add_named(self._build_list_page(), "list")
        self._stack.add_named(self._build_message_page(), "message")

        self._details = DetailsPane(on_remove=self._open_preview)

        inventory_view = Adw.ToolbarView()
        inventory_view.add_top_bar(self._build_header())
        self._banner = Adw.Banner()
        inventory_view.add_top_bar(self._banner)
        self._repair_banner = Adw.Banner(button_label=_("Run Repair"))  # a broken package system
        self._repair_banner.connect("button-clicked", lambda _b: self._open_repair())
        inventory_view.add_top_bar(self._repair_banner)
        inventory_view.set_content(self._stack)

        sidebar_page = Adw.NavigationPage(title=_("Karmel"), tag="inventory", child=inventory_view)
        content_page = Adw.NavigationPage(title=_("Details"), tag="details", child=self._details)

        self._split = Adw.NavigationSplitView(
            sidebar=sidebar_page,
            content=content_page,
            min_sidebar_width=440,
            max_sidebar_width=660,
            sidebar_width_fraction=0.62,
        )
        self._split.connect("notify::show-content", self._on_show_content_changed)

        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        breakpoint.add_setter(self._split, "collapsed", True)
        self.add_breakpoint(breakpoint)

        self.set_content(self._split)

        self._start_scan()

    # -- actions & header -------------------------------------------------

    def _register_actions(self) -> None:
        show_sys = Gio.SimpleAction.new_stateful(
            "show-system", None, GLib.Variant.new_boolean(False),
        )
        show_sys.connect("change-state", self._on_toggle_system)
        self.add_action(show_sys)

        rescan = Gio.SimpleAction.new("rescan", None)
        rescan.connect("activate", lambda *_a: self._start_scan())
        self.add_action(rescan)

        if self._preferences is not None:
            prefs = Gio.SimpleAction.new("preferences", None)
            prefs.connect("activate", lambda *_a: PreferencesDialog(
                self._preferences, on_changed=self._start_scan).present(self))
            self.add_action(prefs)

    def _register_shortcuts(self) -> None:
        ctrl = Gtk.ShortcutController(scope=Gtk.ShortcutScope.LOCAL)
        ctrl.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>f"),
            Gtk.CallbackAction.new(lambda *_a: self._focus_search()),
        ))
        ctrl.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("F5|<Control>r"),
            Gtk.CallbackAction.new(lambda *_a: (self._start_scan(), True)[1]),
        ))
        self.add_controller(ctrl)

    def _focus_search(self) -> bool:
        if self._stack.get_visible_child_name() == "list":
            self._search.grab_focus()
            return True
        return False

    def _build_header(self) -> Adw.HeaderBar:
        self._header_title = Adw.WindowTitle(title=_("Karmel"), subtitle=_("Scanning…"))
        header = Adw.HeaderBar(title_widget=self._header_title)

        cleanup = Gtk.Button(label=_("Clean up system"))
        cleanup.connect("clicked", lambda _b: self._open_cleanup())
        header.pack_start(cleanup)

        history = Gtk.Button(label=_("History"))
        history.connect("clicked", lambda _b: HistoryDialog(on_reinstalled=self._start_scan).present(self))
        header.pack_start(history)

        menu = Gio.Menu()
        menu.append(_("Show system packages"), "win.show-system")
        menu.append(_("Scan again"), "win.rescan")
        if self._preferences is not None:
            menu.append(_("Preferences…"), "win.preferences")
        menu_btn = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            tooltip_text=_("Main menu"),
            menu_model=menu,
        )
        header.pack_end(menu_btn)
        return header

    def _on_toggle_system(self, action: Gio.SimpleAction, value: GLib.Variant) -> None:
        enabled = value.get_boolean()
        action.set_state(value)
        self._show_system_packages = enabled
        self._refresh()

    # -- pages ------------------------------------------------------------

    def _build_scanning_page(self) -> Gtk.Widget:
        self._progress = Gtk.ProgressBar(show_text=True, text=_("Scanning installed software…"))
        heading = Gtk.Label(label=_("Scanning Installed Software"))
        heading.add_css_class("title-2")
        sub = Gtk.Label(
            label=_("Reading APT, Snap, Flatpak, AppImages, and Manual Installs…"),
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        sub.add_css_class("dim-label")
        cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        cancel.add_css_class("pill")
        cancel.connect("clicked", lambda _b: self._worker and self._worker.cancel())

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=12,
            valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
        )
        for widget in (heading, sub, self._progress, cancel):
            box.append(widget)
        clamp = Adw.Clamp(maximum_size=420, child=box, margin_start=24, margin_end=24)
        return clamp

    def _build_controls(self) -> Gtk.Widget:
        """Two-row search, sort, and filter toolbar inside the inventory pane."""
        self._search = Gtk.SearchEntry(hexpand=True, placeholder_text=_("Search name or description…"))
        self._search.connect("search-changed", lambda _e: self._refresh())

        self._sorts = list(SortKey)
        self._sort = self._dropdown([sort_label(k) for k in self._sorts])
        self._descending = Gtk.ToggleButton(
            icon_name="view-sort-descending-symbolic",
            tooltip_text=_("Reverse the order"),
        )
        self._descending.connect("toggled", lambda _b: self._refresh())

        top_row = Gtk.Box(spacing=6)
        for widget in (self._search, self._sort, self._descending):
            top_row.append(widget)

        self._sources = [None, *Source]
        self._source = self._dropdown([_("All sources"), *(s.label for s in Source)])
        self._ratings = [None, *TrustRating]
        self._trust = self._dropdown([_("Any trust rating"), *(r.label for r in TrustRating)])
        self._trust.set_sensitive(False)  # until the trust engine has rated something
        self._trust.set_tooltip_text(_("Trust ratings are not available yet"))

        self._status_label = Gtk.Label(
            label=_("Verifying checksums…"),
            hexpand=True, halign=Gtk.Align.END, xalign=1,
            ellipsize=Pango.EllipsizeMode.END,
            visible=False,
        )
        self._status_label.add_css_class("dim-label")
        self._status_label.add_css_class("caption")

        filter_row = Gtk.Box(spacing=6)
        for widget in (self._source, self._trust, self._status_label):
            filter_row.append(widget)

        bar = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8,
            margin_top=10, margin_bottom=10, margin_start=12, margin_end=12,
        )
        bar.append(top_row)
        bar.append(filter_row)
        return bar

    def _dropdown(self, labels: list[str]) -> Gtk.DropDown:
        dropdown = Gtk.DropDown(model=Gtk.StringList.new(labels))
        dropdown.connect("notify::selected", lambda *_a: self._refresh())
        return dropdown

    def _build_list_page(self) -> Gtk.Widget:
        factory = build_row_factory(self._open_preview)
        self._selection = Gtk.SingleSelection(model=self._store, autoselect=False, can_unselect=True)
        self._selection.connect("notify::selected-item", lambda *_a: self._show_details())
        listview = Gtk.ListView(model=self._selection, factory=factory, show_separators=True)
        listview.connect("activate", self._on_row_activated)
        scrolled = Gtk.ScrolledWindow(child=listview, vexpand=True)

        self._reset_btn = Gtk.Button(label=_("Reset filters"), halign=Gtk.Align.CENTER)
        self._reset_btn.add_css_class("pill")
        self._reset_btn.connect("clicked", lambda _b: self._reset_filters())
        self._empty_status = Adw.StatusPage(
            icon_name="edit-find-symbolic",
            title=_("No Matching Software"),
            description=_("No installed items match your current search or filters."),
            child=self._reset_btn,
        )

        self._list_stack = Gtk.Stack()
        self._list_stack.add_named(scrolled, "items")
        self._list_stack.add_named(self._empty_status, "empty-filter")

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self._build_controls())
        page.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        page.append(self._list_stack)
        return page

    def _build_message_page(self) -> Gtk.Widget:
        self._message = Adw.StatusPage(icon_name="dialog-warning-symbolic")
        again = Gtk.Button(label=_("Scan again"), halign=Gtk.Align.CENTER)
        again.add_css_class("suggested-action")
        again.add_css_class("pill")
        again.connect("clicked", lambda _b: self._start_scan())
        self._message.set_child(again)
        return self._message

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
        total_items = self._inventory.visible(self._show_system_packages)
        items = browse(total_items, self._view())
        self._store.splice(0, self._store.get_n_items(), [ItemObject(i) for i in items])

        self._list_stack.set_visible_child_name("items" if items else "empty-filter")
        if not total_items:
            self._empty_status.set_title(_("No Installed Software"))
            self._empty_status.set_description(_("No installed items were found from available sources."))
            self._reset_btn.set_visible(False)
        elif not items:
            self._empty_status.set_title(_("No Matching Software"))
            self._empty_status.set_description(_("No installed items match your current search or filters."))
            self._reset_btn.set_visible(True)
        summary = count_summary(len(items), len(total_items), show_system=self._show_system_packages)
        self._header_title.set_subtitle(summary)
        self._status_label.set_visible(self._checking_checksums)
        if not items:
            self._details.show_item(None)

    def _reset_filters(self) -> None:
        self._search.set_text("")
        self._source.set_selected(0)
        self._trust.set_selected(0)

    def _on_show_content_changed(self, split: Adw.NavigationSplitView, _pspec) -> None:
        if split.get_collapsed() and not split.get_show_content():
            self._selection.unselect_all()

    def _show_details(self) -> None:
        selected = self._selection.get_selected_item()
        item = selected.item if selected is not None else None
        self._details.show_item(item)
        if self._split.get_collapsed() and item is not None:
            self._split.set_show_content(True)

    def _on_row_activated(self, _listview, position: int) -> None:
        """Open the Removal Preview for the activated item."""
        self._open_preview(self._store.get_item(position).item)

    def _open_preview(self, item: InstalledItem) -> None:
        backend = self._by_source.get(item.source)
        if backend:
            PreviewDialog(
                backend, item, self._inventory.items,
                on_removed=self._start_scan, on_repair=self._open_repair,
            ).present(self)

    def _open_cleanup(self) -> None:
        CleanupDialog(self._by_source, on_cleaned=self._start_scan).present(self)

    def _open_repair(self) -> None:
        RepairDialog(on_repaired=self._start_scan).present(self)

    # -- scanning -----------------------------------------------------------

    def _start_scan(self) -> None:
        if self._checker:
            self._checker.cancel()
        self._checking_checksums = False
        self._progress.set_fraction(0)
        self._header_title.set_subtitle(_("Scanning…"))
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
        self._checking_checksums = self._verify_checksums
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
        self._checking_checksums = False
        self._inventory.apply_checksums(results)
        selected = self._selection.get_selected_item()
        self._refresh()
        if selected is not None:  # the refresh rebuilt the list: keep the open item selected
            for position, row in enumerate(self._store):
                if (row.item.source, row.item.name) == (selected.item.source, selected.item.name):
                    self._selection.set_selected(position)
                    break

    def _show_message(self, title: str, description: str) -> None:
        self._header_title.set_subtitle("")
        self._message.set_title(title)
        self._message.set_description(description)
        self._stack.set_visible_child_name("message")
