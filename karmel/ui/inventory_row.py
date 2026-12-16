"""Inventory row widget setup and binding for Gtk.ListView."""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk, Pango

from karmel.core.model import InstalledItem
from karmel.i18n import _
from karmel.ui.details_pane import set_item_icon
from karmel.ui.dialog_pages import set_accessible_label
from karmel.ui.row_text import describe, trust_icon


def build_row_factory(
    on_remove: Callable[[InstalledItem], None],
    is_selection_mode: Callable[[], bool] = lambda: False,
    is_checked: Callable[[InstalledItem], bool] = lambda _i: False,
    notifier=None,
) -> Gtk.SignalListItemFactory:
    """Create the list-item factory for Karmel's virtualized inventory Gtk.ListView."""
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", _setup_row, on_remove, is_selection_mode, is_checked, notifier)
    factory.connect("bind", _bind_row, is_selection_mode, is_checked)
    factory.connect("unbind", _unbind_row)
    return factory


def _sync_selection_ui(list_item: Gtk.ListItem, is_selection_mode, is_checked) -> None:
    item = getattr(list_item, "_karmel_item", None)
    row = list_item.get_child()
    if item is None or row is None:
        return
    check = row.get_first_child()
    remove = row.get_last_child()
    selecting = is_selection_mode()
    check.set_visible(selecting)
    check.set_active(is_checked(item) if selecting else False)
    remove.set_visible(not selecting)


def _setup_row(
    _factory, list_item: Gtk.ListItem, on_remove: Callable[[InstalledItem], None],
    is_selection_mode, is_checked, notifier,
) -> None:
    check = Gtk.CheckButton(
        valign=Gtk.Align.CENTER, can_target=False, can_focus=False, visible=False,
    )
    icon = Gtk.Image(pixel_size=32, valign=Gtk.Align.CENTER)

    title = Gtk.Label(
        halign=Gtk.Align.START, hexpand=True,
        ellipsize=Pango.EllipsizeMode.END, single_line_mode=True,
    )
    title.add_css_class("heading")
    subtitle = Gtk.Label(
        halign=Gtk.Align.START, hexpand=True,
        ellipsize=Pango.EllipsizeMode.END, single_line_mode=True,
    )
    subtitle.add_css_class("dim-label")
    subtitle.add_css_class("caption")
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
    text.append(title)
    text.append(subtitle)

    shield = Gtk.Image(pixel_size=14, valign=Gtk.Align.CENTER)
    trust = Gtk.Label(halign=Gtk.Align.END)
    trust.add_css_class("caption")
    trust_row = Gtk.Box(spacing=4, halign=Gtk.Align.END)
    trust_row.append(shield)
    trust_row.append(trust)

    size = Gtk.Label(halign=Gtk.Align.END)
    size.add_css_class("dim-label")
    size.add_css_class("caption")
    size.add_css_class("numeric")
    meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
    meta.append(trust_row)
    meta.append(size)

    remove = Gtk.Button(
        icon_name="user-trash-symbolic",
        valign=Gtk.Align.CENTER,
        tooltip_text=_("Preview removal"),
    )
    remove.add_css_class("flat")
    remove.connect("clicked", lambda _b: (
        (item := getattr(list_item, "_karmel_item", None)) and on_remove(item)
    ))

    row = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
    row.append(check)
    row.append(icon)
    row.append(text)
    row.append(meta)
    row.append(remove)
    list_item.set_child(row)
    if notifier is not None:
        list_item._karmel_sig = notifier.connect(
            "changed", lambda _n: _sync_selection_ui(list_item, is_selection_mode, is_checked),
        )


def _bind_row(_factory, list_item: Gtk.ListItem, is_selection_mode, is_checked) -> None:
    obj = list_item.get_item()
    if obj is None:
        return
    item = obj.item
    list_item._karmel_item = item
    row = list_item.get_child()
    check = row.get_first_child()
    icon = check.get_next_sibling()
    text = icon.get_next_sibling()
    meta = text.get_next_sibling()
    remove = meta.get_next_sibling()

    title, subtitle = text.get_first_child(), text.get_last_child()
    trust_row, size = meta.get_first_child(), meta.get_last_child()
    shield, trust = trust_row.get_first_child(), trust_row.get_last_child()

    described = describe(item)
    set_item_icon(icon, item)
    title.set_label(described.title)
    subtitle.set_label(described.subtitle)
    shield.set_from_icon_name(trust_icon(described.trust_level))
    trust.set_label(described.trust)
    size.set_label(described.size)
    action_label = _("Preview removal of {name}").format(name=item.display_name or item.name)
    remove.set_tooltip_text(action_label)
    set_accessible_label(remove, action_label)
    _sync_selection_ui(list_item, is_selection_mode, is_checked)


def _unbind_row(_factory, list_item: Gtk.ListItem) -> None:
    list_item._karmel_item = None
