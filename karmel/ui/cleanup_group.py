"""The Cleanup group of a Preview: one expandable row and checkbox per step. Shared by the Removal
Preview and "Clean up system", so both show and tick the steps the same way."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from gi.repository import Adw, GLib, Gtk

from karmel.core.model import CleanupKind, CleanupStep
from karmel.ui.dialog_pages import plain_action_row, plain_expander_row, set_accessible_label
from karmel.ui.preview_text import CLEANUP_HEADING, cleanup_entry_text, cleanup_step_text


def build_cleanup_group(steps: Sequence[CleanupStep], ticks: dict[CleanupKind, bool],
                        on_tick: Callable[[], None] = lambda: None) -> Adw.PreferencesGroup:
    """Each step ticked by default (not when skipped, which also greys the box) and expandable to
    what it would remove. A change is written to `ticks`, then on_tick() is called."""
    group = Adw.PreferencesGroup(title=GLib.markup_escape_text(CLEANUP_HEADING))
    for step in steps:
        title, subtitle = cleanup_step_text(step)
        has_entries = bool(step.entries)
        row = plain_expander_row(title, subtitle, enable_expansion=has_entries)
        check = Gtk.CheckButton(
            active=has_entries and step.ticked and ticks.get(step.kind, True),
            sensitive=has_entries and not step.skipped,
            valign=Gtk.Align.CENTER,
        )
        set_accessible_label(check, title)

        def toggled(c, kind=step.kind):
            ticks[kind] = c.get_active()
            on_tick()

        check.connect("toggled", toggled)
        row.add_prefix(check)
        for entry in step.entries:
            name, detail = cleanup_entry_text(entry)
            row.add_row(plain_action_row(name, detail))
        group.add(row)
    return group
