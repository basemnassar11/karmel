"""Header bar and search/sort/filter toolbar for the main inventory pane."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Adw, Gio, Gtk, Pango

from karmel.core.browse import SortKey
from karmel.core.model import Source, TrustRating
from karmel.i18n import _
from karmel.ui.details_text import sort_label
from karmel.ui.dialog_pages import set_accessible_label


@dataclass(frozen=True)
class HeaderWidgets:
    bar: Adw.HeaderBar
    title: Adw.WindowTitle
    cleanup_icon: Gtk.Image
    cleanup_label: Gtk.Label
    history_icon: Gtk.Image
    history_label: Gtk.Label


@dataclass(frozen=True)
class ToolbarWidgets:
    root: Gtk.Box
    search: Gtk.SearchEntry
    sort: Gtk.DropDown
    descending: Gtk.ToggleButton
    source: Gtk.DropDown
    trust: Gtk.DropDown
    filter_row: Gtk.Box
    status_label: Gtk.Label


def _header_button(
    icon_name: str,
    label_text: str,
    on_click: Callable[[], None],
) -> tuple[Gtk.Button, Gtk.Image, Gtk.Label]:
    icon = Gtk.Image(icon_name=icon_name, visible=False)
    label = Gtk.Label(label=label_text)
    box = Gtk.Box(spacing=6)
    box.append(icon)
    box.append(label)
    button = Gtk.Button(child=box, tooltip_text=label_text)
    set_accessible_label(button, label_text)
    button.connect("clicked", lambda _b: on_click())
    return button, icon, label


def build_header(
    *,
    has_preferences: bool,
    on_cleanup: Callable[[], None],
    on_history: Callable[[], None],
) -> HeaderWidgets:
    """Build the inventory pane's Adw.HeaderBar with responsive action buttons."""
    title = Adw.WindowTitle(title=_("Karmel"), subtitle=_("Scanning…"))
    header = Adw.HeaderBar(title_widget=title)

    cleanup, cleanup_icon, cleanup_label = _header_button(
        "edit-clear-all-symbolic", _("Clean up system"), on_cleanup,
    )
    header.pack_start(cleanup)

    history, history_icon, history_label = _header_button(
        "document-open-recent-symbolic", _("History"), on_history,
    )
    header.pack_start(history)

    menu = Gio.Menu()
    menu.append(_("Show system packages"), "win.show-system")
    menu.append(_("Scan again"), "win.rescan")
    if has_preferences:
        menu.append(_("Preferences…"), "win.preferences")
    menu_btn = Gtk.MenuButton(
        icon_name="open-menu-symbolic",
        tooltip_text=_("Main menu"),
        menu_model=menu,
    )
    set_accessible_label(menu_btn, _("Main menu"))
    header.pack_end(menu_btn)
    return HeaderWidgets(
        bar=header,
        title=title,
        cleanup_icon=cleanup_icon,
        cleanup_label=cleanup_label,
        history_icon=history_icon,
        history_label=history_label,
    )


def _dropdown(labels: list[str], accessible_name: str, on_change: Callable[[], None]) -> Gtk.DropDown:
    dropdown = Gtk.DropDown(model=Gtk.StringList.new(labels))
    set_accessible_label(dropdown, accessible_name)
    dropdown.connect("notify::selected", lambda *_a: on_change())
    return dropdown


def build_toolbar(on_change: Callable[[], None]) -> ToolbarWidgets:
    """Build the search, sort, and filter toolbar inside the inventory pane."""
    search = Gtk.SearchEntry(hexpand=True, placeholder_text=_("Search software…"))
    set_accessible_label(search, _("Search software"))
    search.connect("search-changed", lambda _e: on_change())
    search.connect("stop-search", lambda e: e.set_text(""))

    sort = _dropdown([sort_label(k) for k in SortKey], _("Sort by"), on_change)
    descending = Gtk.ToggleButton(
        icon_name="view-sort-descending-symbolic",
        tooltip_text=_("Reverse the order"),
    )
    set_accessible_label(descending, _("Reverse the order"))
    descending.connect("toggled", lambda _b: on_change())

    top_row = Gtk.Box(spacing=6)
    for widget in (search, sort, descending):
        top_row.append(widget)

    source = _dropdown([_("All sources"), *(s.label for s in Source)], _("Filter by source"), on_change)
    trust = _dropdown([_("Any trust rating"), *(r.label for r in TrustRating)], _("Filter by trust rating"), on_change)
    trust.set_sensitive(False)  # until the trust engine has rated something
    trust.set_tooltip_text(_("Trust ratings are not available yet"))

    status_label = Gtk.Label(
        label=_("Verifying checksums…"),
        halign=Gtk.Align.START,
        ellipsize=Pango.EllipsizeMode.END,
        visible=False,
    )
    status_label.add_css_class("dim-label")
    status_label.add_css_class("caption")

    filter_row = Gtk.Box(spacing=6)
    filter_row.append(source)
    filter_row.append(trust)

    bar = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=8,
        margin_top=10, margin_bottom=10, margin_start=12, margin_end=12,
    )
    bar.append(top_row)
    bar.append(filter_row)
    bar.append(status_label)
    return ToolbarWidgets(
        root=bar,
        search=search,
        sort=sort,
        descending=descending,
        source=source,
        trust=trust,
        filter_row=filter_row,
        status_label=status_label,
    )
