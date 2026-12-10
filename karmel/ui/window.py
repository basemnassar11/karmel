"""The main window: a thin GTK layer over the core inventory."""

from __future__ import annotations

from gi.repository import Adw, Gio, GObject, Gtk

from karmel.core.classification import is_application
from karmel.core.inventory import Inventory
from karmel.core.model import InstalledItem
from karmel.i18n import _
from karmel.ui.row_text import TRUST_NOTE, describe, details, unavailable_notice
from karmel.ui.scan_worker import ScanWorker


class ItemObject(GObject.Object):
    """Wraps an InstalledItem so it can live in a Gio.ListStore."""

    def __init__(self, item: InstalledItem):
        super().__init__()
        self.item = item


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, backends, **kwargs):
        super().__init__(title=_("Karmel"), default_width=720, default_height=640, **kwargs)
        self._backends = backends
        self._worker: ScanWorker | None = None

        self._store = Gio.ListStore.new(ItemObject)
        self._filter = Gtk.CustomFilter.new(self._matches)
        self._model = Gtk.FilterListModel(model=self._store, filter=self._filter)

        self._show_system = Gtk.ToggleButton(label=_("Show system packages"))
        self._show_system.connect("toggled", lambda _b: self._filter.changed(Gtk.FilterChange.DIFFERENT))
        header = Adw.HeaderBar()
        header.pack_end(self._show_system)

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_scanning_page(), "scanning")
        self._stack.add_named(self._build_list_page(), "list")
        self._stack.add_named(self._build_message_page(), "message")

        view = Adw.ToolbarView()
        view.add_top_bar(header)
        self._banner = Adw.Banner()
        view.add_top_bar(self._banner)
        view.set_content(self._stack)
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

    def _build_list_page(self) -> Gtk.Widget:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self._selection = Gtk.SingleSelection(model=self._model, autoselect=False, can_unselect=True)
        self._selection.connect("notify::selected-item", self._show_details)
        listview = Gtk.ListView(model=self._selection, factory=factory)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(Gtk.ScrolledWindow(child=listview, vexpand=True))
        page.append(self._build_details())
        return page

    def _build_details(self) -> Gtk.Widget:
        self._details_title = Gtk.Label(xalign=0, halign=Gtk.Align.START)
        self._details_title.add_css_class("heading")
        self._details_evidence = Gtk.Label(xalign=0, halign=Gtk.Align.START, wrap=True,
                                          selectable=True)
        note = Gtk.Label(label=TRUST_NOTE, xalign=0, halign=Gtk.Align.START, wrap=True)
        note.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12,
                      margin_bottom=12, margin_start=12, margin_end=12)
        for w in (self._details_title, self._details_evidence, note):
            box.append(w)
        self._show_details()
        return box

    def _show_details(self, *_args) -> None:
        obj = self._selection.get_selected_item()
        if obj is None:
            self._details_title.set_label(_("Select an item to see why it has its Trust Rating."))
            self._details_evidence.set_label("")
            return
        text = details(obj.item)
        self._details_title.set_label(f"{text.title}: {text.rating}")
        self._details_evidence.set_label("\n".join(f"• {line}" for line in text.evidence))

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

    def _matches(self, obj: ItemObject) -> bool:
        return self._show_system.get_active() or is_application(obj.item)

    # -- scanning -----------------------------------------------------------

    def _start_scan(self) -> None:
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
        items = sorted(inventory.items, key=lambda i: i.name.casefold())
        self._store.splice(0, self._store.get_n_items(), [ItemObject(i) for i in items])
        notice = unavailable_notice(inventory.unavailable)
        self._banner.set_title(notice)
        self._banner.set_revealed(bool(notice))
        self._stack.set_visible_child_name("list")

    def _show_message(self, title: str, description: str) -> None:
        self._message.set_title(title)
        self._message.set_description(description)
        self._stack.set_visible_child_name("message")
