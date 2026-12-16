"""Shared page builders for the 5-state Operation dialogs (Preview, Cleanup, Repair, Reinstall)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Adw, Gtk, Pango

from karmel.i18n import _
from karmel.launcher import Outcome, OutcomeKind


def escape_markup(text: str) -> str:
    """Escape &, <, and > for GTK/Adw markup properties without altering quotes."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def clamp_fraction(done: int | float, total: int | float) -> float:
    """Clamp progress fractions into [0.0, 1.0] safely, even if total <= 0."""
    if total <= 0:
        return 0.0
    return min(1.0, max(0.0, done / total))


def set_accessible_label(widget: Gtk.Widget, label: str) -> None:
    """Set the screen-reader accessible label on a widget."""
    widget.update_property([Gtk.AccessibleProperty.LABEL], [label])


def plain_action_row(title: str, subtitle: str = "", **kwargs) -> Adw.ActionRow:
    """Build an Adw.ActionRow with markup disabled before setting title/subtitle."""
    row = Adw.ActionRow(use_markup=False, **kwargs)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def plain_expander_row(title: str, subtitle: str = "", **kwargs) -> Adw.ExpanderRow:
    """Build an Adw.ExpanderRow with markup disabled before setting title/subtitle."""
    row = Adw.ExpanderRow(use_markup=False, **kwargs)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


@dataclass(frozen=True)
class OperatingWidgets:
    page: Gtk.Widget
    label: Gtk.Label
    progress: Gtk.ProgressBar
    cancel: Gtk.Button
    reason: Gtk.Label


def build_working_page(
    title: str,
    *,
    progress: bool = False,
    on_cancel: Callable[[], None] | None = None,
) -> tuple[Gtk.Widget, Gtk.ProgressBar | None]:
    """Build the scanning/simulating state page with a progress bar or spinner."""
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=14,
        valign=Gtk.Align.CENTER,
    )
    bar: Gtk.ProgressBar | None = None
    if progress:
        bar = Gtk.ProgressBar(show_text=True, text=title, ellipsize=Pango.EllipsizeMode.END)
        heading = Gtk.Label(label=title, wrap=True, justify=Gtk.Justification.CENTER)
        heading.add_css_class("heading")
        box.append(heading)
        box.append(bar)
    else:
        spinner = Gtk.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        spinner.start()
        label = Gtk.Label(label=title, wrap=True, justify=Gtk.Justification.CENTER)
        label.add_css_class("heading")
        box.append(spinner)
        box.append(label)
    if on_cancel is not None:
        cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        cancel.add_css_class("pill")
        cancel.connect("clicked", lambda _b: on_cancel())
        box.append(cancel)
    return Adw.Clamp(maximum_size=360, child=box, margin_start=24, margin_end=24), bar


def build_operating_page(
    initial_phase: str,
    on_cancel: Callable[[], None],
) -> OperatingWidgets:
    """Build the active privileged-execution state page."""
    label = Gtk.Label(label=initial_phase, wrap=True, justify=Gtk.Justification.CENTER)
    label.add_css_class("heading")
    progress = Gtk.ProgressBar()
    cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
    cancel.add_css_class("pill")
    cancel.connect("clicked", lambda _b: on_cancel())
    reason = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, visible=False)
    reason.add_css_class("dim-label")
    reason.add_css_class("caption")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER)
    for widget in (label, progress, cancel, reason):
        box.append(widget)
    page = Adw.Clamp(maximum_size=380, child=box, margin_start=24, margin_end=24)
    return OperatingWidgets(page=page, label=label, progress=progress, cancel=cancel, reason=reason)


def build_outcome_page(on_action: Callable[[], None]) -> tuple[Adw.StatusPage, Gtk.Button]:
    """Build the finished/error outcome status page with a centered pill action button."""
    page = Adw.StatusPage()
    button = Gtk.Button(halign=Gtk.Align.CENTER)
    button.add_css_class("suggested-action")
    button.add_css_class("pill")
    button.connect("clicked", lambda _b: on_action())
    page.set_child(button)
    return page, button


def outcome_icon_name(outcome: Outcome) -> str:
    """Pick a calm, factual symbolic icon for an Operation outcome."""
    if outcome.kind is OutcomeKind.DONE:
        return "emblem-ok-symbolic"
    if outcome.kind is OutcomeKind.CANCELLED or outcome.nothing_changed:
        return "dialog-information-symbolic"
    return "dialog-warning-symbolic"


def build_confirm_bar(
    label: str,
    on_confirm: Callable[[], None],
    *,
    destructive: bool = False,
) -> tuple[Gtk.Box, Gtk.Button, Gtk.Label]:
    """Build the bottom confirm bar, hidden by default outside the Result state."""
    button = Gtk.Button(label=label, sensitive=False, halign=Gtk.Align.FILL)
    button.add_css_class("destructive-action" if destructive else "suggested-action")
    button.connect("clicked", lambda _b: on_confirm())

    reason = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, visible=False)
    reason.add_css_class("dim-label")
    reason.add_css_class("caption")

    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=6,
        margin_top=12, margin_bottom=12, margin_start=12, margin_end=12,
        visible=False,
    )
    box.append(button)
    box.append(reason)
    return box, button, reason


def set_confirm_state(button: Gtk.Button, reason_label: Gtk.Label, label: str, sensitive: bool, reason: str) -> None:
    """Update the confirm button sensitivity and show/hide the reason caption cleanly."""
    button.set_label(label)
    if isinstance(child := button.get_child(), Gtk.Label):
        child.set_ellipsize(Pango.EllipsizeMode.END)
    button.set_sensitive(sensitive)
    reason_label.set_label(reason)
    reason_label.set_visible(bool(reason))
