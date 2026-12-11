"""The main window: a thin GTK layer over the core inventory."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gio, GLib, GObject, Gtk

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
from karmel.ui.dialog_pages import clamp_fraction, escape_markup
from karmel.ui.history_dialog import HistoryDialog
from karmel.ui.inventory_row import build_row_factory
from karmel.ui.inventory_toolbar import build_header, build_message_page, build_scanning_page, build_toolbar
from karmel.ui.preferences_dialog import PreferencesDialog
from karmel.ui.preview_dialog import PreviewDialog
from karmel.ui.repair_dialog import RepairDialog
from karmel.ui.row_text import count_summary, unavailable_notice
from karmel.ui.scan_worker import ScanWorker
from karmel.ui.selection_bar import (
    SelectionController, SelectionNotifier, SelectionState, attach_window_shortcuts, build_selection_bar, item_key,
)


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
        self._scan_gen = 0
        self._destroyed = False
        self._show_system_packages = False
        self._checking_checksums = False

        self._inventory = Inventory()
        self._store = Gio.ListStore.new(ItemObject)
        self._selection_state = SelectionState()
        self._selection_notifier = SelectionNotifier()

        self._register_actions()
        self._register_shortcuts()

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_scanning_page(), "scanning")
        self._stack.add_named(self._build_list_page(), "list")
        self._stack.add_named(self._build_message_page(), "message")

        self._details = DetailsPane(on_remove=self._open_preview)

        self._header = build_header(
            has_preferences=self._preferences is not None,
            on_cleanup=self._open_cleanup,
            on_history=self._open_history,
            on_toggle_select=self._set_selection_mode,
        )
        self._select_toggle = self._header.select_toggle
        self._header_title = self._header.title
        self._sel_ctrl = SelectionController(
            state=self._selection_state, notifier=self._selection_notifier,
            toggle=self._select_toggle, listview=self._listview,
            selection=self._selection, store=self._store,
            bar=self._selection_bar, details=self._details,
            all_items=lambda: self._inventory.items,
            on_show_details=self._show_details, on_open_batch=self._open_batch_preview,
        )

        inventory_view = Adw.ToolbarView()
        inventory_view.add_top_bar(self._header.bar)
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
            sidebar_width_fraction=0.58,
        )
        self._split.connect("notify::show-content", self._on_show_content_changed)

        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        breakpoint.add_setter(self._split, "collapsed", True)
        self.add_breakpoint(breakpoint)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 540sp"))
        narrow.add_setter(self._split, "collapsed", True)
        narrow.add_setter(self._header.cleanup_label, "visible", False)
        narrow.add_setter(self._header.cleanup_icon, "visible", True)
        narrow.add_setter(self._header.history_label, "visible", False)
        narrow.add_setter(self._header.history_icon, "visible", True)
        narrow.add_setter(self._header.select_label, "visible", False)
        narrow.add_setter(self._header.select_icon, "visible", True)
        narrow.add_setter(self._toolbar.filter_row, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(narrow)

        self.connect("destroy", self._on_destroy)
        self.set_content(self._split)

        self._start_scan()

    def _on_destroy(self, _win) -> None:
        self._destroyed = True
        if self._worker:
            self._worker.cancel()
        if self._checker:
            self._checker.cancel()

    # -- actions & header -------------------------------------------------

    def _register_actions(self) -> None:
        show_sys = Gio.SimpleAction.new_stateful(
            "show-system", None, GLib.Variant.new_boolean(False),
        )
        show_sys.connect("change-state", self._on_toggle_system)
        self.add_action(show_sys)

        rescan = Gio.SimpleAction.new("rescan", None)
        rescan.connect("activate", lambda *_a: self._request_scan())
        self.add_action(rescan)

        if self._preferences is not None:
            prefs = Gio.SimpleAction.new("preferences", None)
            prefs.connect("activate", lambda *_a: self._open_preferences())
            self.add_action(prefs)

    def _register_shortcuts(self) -> None:
        attach_window_shortcuts(
            self,
            on_focus_search=self._focus_search,
            on_rescan=self._request_scan,
            on_select_all=self._select_all_shortcut,
            on_escape=self._escape_shortcut,
        )

    def _request_scan(self) -> bool:
        if self.get_visible_dialog() is not None:
            return False
        self._start_scan()
        return True

    def _focus_search(self) -> bool:
        if self.get_visible_dialog() is None and self._stack.get_visible_child_name() == "list":
            self._search.grab_focus()
            return True
        return False

    def _on_toggle_system(self, action: Gio.SimpleAction, value: GLib.Variant) -> None:
        enabled = value.get_boolean()
        action.set_state(value)
        self._show_system_packages = enabled
        self._refresh()

    # -- pages ------------------------------------------------------------

    def _build_scanning_page(self) -> Gtk.Widget:
        page, self._progress = build_scanning_page(lambda: self._worker and self._worker.cancel())
        return page

    def _build_controls(self) -> Gtk.Widget:
        self._toolbar = build_toolbar(self._refresh)
        self._search = self._toolbar.search
        self._sorts = list(SortKey)
        self._sort = self._toolbar.sort
        self._descending = self._toolbar.descending
        self._sources = [None, *Source]
        self._source = self._toolbar.source
        self._ratings = [None, *TrustRating]
        self._trust = self._toolbar.trust
        self._status_label = self._toolbar.status_label
        return self._toolbar.root

    def _build_list_page(self) -> Gtk.Widget:
        factory = build_row_factory(
            self._open_preview,
            is_selection_mode=lambda: self._selection_state.active,
            is_checked=self._selection_state.is_selected,
            notifier=self._selection_notifier,
        )
        self._selection = Gtk.SingleSelection(model=self._store, autoselect=False, can_unselect=True)
        self._selection.connect("notify::selected-item", lambda *_a: self._show_details())
        self._listview = Gtk.ListView(model=self._selection, factory=factory, show_separators=True)
        self._listview.connect("activate", self._on_row_activated)
        scrolled = Gtk.ScrolledWindow(child=self._listview, vexpand=True)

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

        self._selection_bar = build_selection_bar(
            on_select_all=lambda: self._sel_ctrl.select_all_visible(),
            on_clear=lambda: self._sel_ctrl.clear(),
            on_remove=self._open_batch_preview,
        )
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self._build_controls())
        page.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        page.append(self._list_stack)
        page.append(self._selection_bar.bar)
        return page

    def _build_message_page(self) -> Gtk.Widget:
        self._message = build_message_page(self._start_scan)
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
        if self._selection_state.active:
            self._sel_ctrl.sync()
        elif not items:
            self._details.show_item(None)

    def _reset_filters(self) -> None:
        self._search.set_text("")
        self._source.set_selected(0)
        self._trust.set_selected(0)
        if self._search.get_visible():
            self._search.grab_focus()

    def _on_show_content_changed(self, split: Adw.NavigationSplitView, _pspec) -> None:
        if split.get_collapsed() and not split.get_show_content():
            self._selection.unselect_all()

    def _show_details(self) -> None:
        if self._selection_state.active:
            return
        selected = self._selection.get_selected_item()
        item = selected.item if selected is not None else None
        self._details.show_item(item)
        if self._split.get_collapsed():
            if item is not None:
                self._split.set_show_content(True)
            else:
                self._split.set_show_content(False)

    def _on_row_activated(self, _listview, position: int) -> None:
        """Toggle check in Selection Mode, or open Removal Preview in normal mode."""
        if (item_obj := self._store.get_item(position)) is None:
            return
        if self._selection_state.active:
            self._selection_state.toggle(item_obj.item)
            self._sel_ctrl.sync()
            return
        self._open_preview(item_obj.item)

    def _set_selection_mode(self, active: bool) -> None:
        if hasattr(self, "_sel_ctrl"):
            self._sel_ctrl.set_mode(active)

    def _select_all_shortcut(self) -> bool:
        if self.get_visible_dialog() is None and self._selection_state.active:
            self._sel_ctrl.select_all_visible()
            return True
        return False

    def _escape_shortcut(self) -> bool:
        if self.get_visible_dialog() is None and self._selection_state.active:
            self._sel_ctrl.set_mode(False)
            return True
        return False

    def _open_batch_preview(self) -> None:
        if self.get_visible_dialog() is not None:
            return
        items = self._sel_ctrl.selected_items()
        if not items:
            return
        if len(items) == 1:
            self._open_preview(items[0])
            return
        PreviewDialog(
            self._by_source, items, self._inventory.items,
            on_removed=self._start_scan, on_repair=self._open_repair,
        ).present(self)

    def _open_preview(self, item: InstalledItem) -> None:
        if self.get_visible_dialog() is not None:
            return
        backend = self._by_source.get(item.source)
        if backend:
            PreviewDialog(
                backend, item, self._inventory.items,
                on_removed=self._start_scan, on_repair=self._open_repair,
            ).present(self)

    def _open_cleanup(self) -> None:
        if self.get_visible_dialog() is None:
            CleanupDialog(self._by_source, on_cleaned=self._start_scan).present(self)

    def _open_repair(self) -> None:
        if self.get_visible_dialog() is None:
            RepairDialog(on_repaired=self._start_scan).present(self)

    def _open_history(self) -> None:
        if self.get_visible_dialog() is None:
            HistoryDialog(on_reinstalled=self._start_scan).present(self)

    def _open_preferences(self) -> None:
        if self._preferences is not None and self.get_visible_dialog() is None:
            PreferencesDialog(self._preferences, on_changed=self._start_scan).present(self)

    # -- scanning -----------------------------------------------------------

    def _start_scan(self) -> None:
        self._set_selection_mode(False)
        if self._worker:
            self._worker.cancel()
        if self._checker:
            self._checker.cancel()
            self._checker = None
        self._scan_gen += 1
        gen = self._scan_gen
        self._checking_checksums = False
        self._banner.set_revealed(False)
        self._repair_banner.set_revealed(False)
        self._progress.set_fraction(0)
        self._header_title.set_subtitle(_("Scanning…"))
        self._stack.set_visible_child_name("scanning")
        worker = ScanWorker(
            self._backends,
            on_progress=lambda d, t: (not self._destroyed and worker is self._worker) and self._on_progress(d, t),
            on_done=lambda inv: (not self._destroyed and worker is self._worker) and self._on_done(inv, gen),
            on_cancelled=lambda: (not self._destroyed and worker is self._worker) and self._show_message(
                _("Scan cancelled"), _("The list may be incomplete.")),
            on_failed=lambda e: (not self._destroyed and worker is self._worker) and self._show_message(
                _("Scan failed"), str(e)),
        )
        self._worker = worker
        worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        self._progress.set_fraction(clamp_fraction(done, total) if total else 1.0)

    def _on_done(self, inventory: Inventory, gen: int) -> None:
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
        BackgroundCall(
            lambda: describe_problem("/"),
            on_done=lambda p: (not self._destroyed and gen == self._scan_gen) and self._on_health(p),
            on_failed=lambda _e: None,
        ).start()
        if self._verify_checksums:
            checker = ChecksumWorker(
                Path("/"), inventory.items, ChecksumCache(default_cache_path()),
                on_done=lambda r: (not self._destroyed and checker is self._checker) and self._on_checked(r),
            )
            self._checker = checker
            checker.start()

    def _on_health(self, problem: str) -> None:
        self._repair_banner.set_title(problem)
        self._repair_banner.set_revealed(bool(problem))

    def _on_checked(self, results: dict[str, ChecksumCheck]) -> None:
        self._checking_checksums = False
        self._inventory.apply_checksums(results)
        selected = self._selection.get_selected_item()
        selected_key = item_key(selected.item) if selected is not None else None
        self._refresh()
        if selected_key is not None:  # the refresh rebuilt the list: keep the open item selected
            for position, row in enumerate(self._store):
                if item_key(row.item) == selected_key:
                    self._selection.set_selected(position)
                    break

    def _show_message(self, title: str, description: str) -> None:
        self._header_title.set_subtitle("")
        self._message.set_title(title)
        self._message.set_description(escape_markup(description))
        self._stack.set_visible_child_name("message")
