"""The Removal Preview dialog: a thin GTK layer over core planning."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from karmel.backends.base import SourceBackend
from karmel.core.model import CleanupKind, InstalledItem, Preview, RemovalMode
from karmel.i18n import _
from karmel.machine_facts import read_machine_facts
from karmel.ui.preview_text import (
    CLEANUP_HEADING, DEPENDENTS_HEADING, LEFTOVERS_HEADING, ORPHANS_HEADING, cleanup_entry_text,
    cleanup_step_text, confirm_text, file_lines, leftover_text, refusal_lines, space_text,
)
from karmel.ui.preview_worker import PreviewWorker


class PreviewDialog(Adw.Dialog):
    def __init__(self, backend: SourceBackend, item: InstalledItem,
                 inventory: Sequence[InstalledItem] = ()):
        super().__init__(title=item.name, content_width=480, content_height=560)
        self._backend = backend
        self._item = item
        self._machine = read_machine_facts()
        self._inventory = inventory
        self._leftover_ticks: dict[Path, bool] = {}  # the user's changes to the mode's defaults
        self._step_ticks: dict[CleanupKind, bool] = {}  # likewise for Cleanup Steps
        self._mode = RemovalMode.REMOVE
        self._keep: set[str] = set()  # unticked Orphaned Dependencies
        self._worker: PreviewWorker | None = None
        self._shown: list[Adw.PreferencesGroup] = []

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_working_page(), "working")
        self._stack.add_named(self._build_result_page(), "result")
        self._stack.add_named(self._build_error_page(), "error")

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(self._stack)
        view.add_bottom_bar(self._build_confirm_bar())
        self.set_child(view)

        self.connect("closed", lambda _d: self._cancel_worker())
        self._replan()

    # -- pages ------------------------------------------------------------

    def _build_working_page(self) -> Gtk.Widget:
        self._progress = Gtk.ProgressBar(show_text=True, text=_("Working out what would be removed…"))
        cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        cancel.connect("clicked", lambda _b: self._cancel_and_close())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      margin_start=36, margin_end=36)
        box.append(self._progress)
        box.append(cancel)
        return box

    def _build_result_page(self) -> Gtk.Widget:
        # Start/end alignment only, so the layout mirrors in RTL.
        remove = Gtk.ToggleButton(label=_("Remove"), active=True)
        complete = Gtk.ToggleButton(label=_("Remove completely"), group=remove)
        remove.connect("toggled", self._on_mode, RemovalMode.REMOVE)
        complete.connect("toggled", self._on_mode, RemovalMode.REMOVE_COMPLETELY)
        modes = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=12)
        modes.add_css_class("linked")
        modes.append(remove)
        modes.append(complete)

        self._space = Gtk.Label(margin_top=6, margin_bottom=6)
        self._space.add_css_class("dim-label")
        self._groups = Adw.PreferencesPage()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(modes)
        box.append(self._space)
        box.append(Gtk.ScrolledWindow(child=self._groups, vexpand=True))
        return box

    def _build_error_page(self) -> Gtk.Widget:
        self._error = Adw.StatusPage(title=_("Could not work out the result"))
        return self._error

    def _build_confirm_bar(self) -> Gtk.Widget:
        self._confirm = Gtk.Button(label=_("Remove"), sensitive=False, halign=Gtk.Align.FILL)
        self._confirm.add_css_class("destructive-action")
        self._reason = Gtk.Label()
        self._reason.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(self._confirm)
        box.append(self._reason)
        return box

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        """Every tick or mode change re-plans; an in-flight plan is cancelled first."""
        self._cancel_worker()
        self._progress.set_fraction(0)
        self._stack.set_visible_child_name("working")
        worker = PreviewWorker(
            self._backend, self._item, self._mode, frozenset(self._keep), self._machine,
            inventory=self._inventory, home=Path.home(), system_root=Path("/"),
            on_progress=lambda d, t: self._current(worker) and self._progress.set_fraction(d / t),
            on_done=lambda p: self._current(worker) and self._show(p),
            on_cancelled=lambda: None,
            on_failed=lambda e: self._current(worker) and self._fail(e),
        )
        self._worker = worker
        worker.start()

    def _current(self, worker: PreviewWorker) -> bool:
        return worker is self._worker  # a cancelled plan may still report; ignore it

    def _cancel_worker(self) -> None:
        if self._worker:
            self._worker.cancel()
            self._worker = None

    def _cancel_and_close(self) -> None:
        self._cancel_worker()
        self.close()

    def _on_mode(self, button: Gtk.ToggleButton, mode: RemovalMode) -> None:
        if button.get_active() and mode is not self._mode:
            self._mode = mode
            self._leftover_ticks.clear()  # each mode starts from its own defaults
            self._replan()

    def _on_tick(self, check: Gtk.CheckButton, name: str) -> None:
        (self._keep.discard if check.get_active() else self._keep.add)(name)
        self._replan()

    # -- showing a Preview -----------------------------------------------------

    def _show(self, preview: Preview) -> None:
        self._clear_groups()
        self._add_notes(_("Karmel will not remove this"), refusal_lines(preview))
        self._add_notes(_("Please note"), list(preview.warnings))
        ticked = [(i, True) for i in preview.orphaned_dependencies]
        unticked = [(i, False) for i in preview.kept_dependencies]
        self._add_group(ORPHANS_HEADING, sorted(ticked + unticked, key=lambda t: t[0].name), tickable=True)
        self._add_group(DEPENDENTS_HEADING, [(i, True) for i in preview.dependent_items], tickable=False)
        self._add_notes(_("Files"), file_lines(preview))
        self._add_leftover_group(preview)
        self._add_cleanup_group(preview)
        self._space.set_label(space_text(preview))
        confirm = confirm_text(preview)
        self._confirm.set_label(confirm.label)
        self._confirm.set_sensitive(confirm.sensitive)
        self._reason.set_label(confirm.reason)
        self._stack.set_visible_child_name("result")

    def _add_leftover_group(self, preview: Preview) -> None:
        """Leftover User Data: always listed, ticked by default only under Remove completely.

        Ticking changes nothing yet: removing user data arrives in a later version.
        """
        if not preview.leftover_user_data:
            return
        group = Adw.PreferencesGroup(title=LEFTOVERS_HEADING)
        for entry in preview.leftover_user_data:
            title, subtitle = leftover_text(entry)
            row = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=subtitle)
            check = Gtk.CheckButton(active=self._leftover_ticks.get(entry.path, entry.ticked),
                                    valign=Gtk.Align.CENTER)
            check.connect("toggled", lambda c, p=entry.path: self._leftover_ticks.__setitem__(p, c.get_active()))
            row.add_prefix(check)
            row.set_activatable_widget(check)
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _add_cleanup_group(self, preview: Preview) -> None:
        """Cleanup Steps: each ticked by default and expandable to the items it would remove.

        Ticking changes nothing yet: running the steps arrives in a later version.
        """
        if not preview.cleanup_steps:
            return
        group = Adw.PreferencesGroup(title=CLEANUP_HEADING)
        for step in preview.cleanup_steps:
            title, subtitle = cleanup_step_text(step)
            row = Adw.ExpanderRow(title=GLib.markup_escape_text(title),
                                  subtitle=GLib.markup_escape_text(subtitle))
            check = Gtk.CheckButton(active=step.ticked and self._step_ticks.get(step.kind, True),
                                    sensitive=not step.skipped, valign=Gtk.Align.CENTER)
            check.connect("toggled", lambda c, k=step.kind: self._step_ticks.__setitem__(k, c.get_active()))
            row.add_prefix(check)
            for entry in step.entries:
                name, detail = cleanup_entry_text(entry)
                row.add_row(Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=detail))
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _clear_groups(self) -> None:
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []

    def _add_notes(self, title: str, lines: list[str]) -> None:
        if not lines:
            return
        group = Adw.PreferencesGroup(title=title)
        for line in lines:
            row = Adw.ActionRow(title=GLib.markup_escape_text(line), title_lines=0)
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _add_group(self, title: str, rows: list, *, tickable: bool) -> None:
        if not rows:
            return
        group = Adw.PreferencesGroup(title=title)
        for item, ticked in rows:
            row = Adw.ActionRow(title=GLib.markup_escape_text(item.name),
                                subtitle=GLib.format_size(item.installed_size))
            if tickable:
                check = Gtk.CheckButton(active=ticked, valign=Gtk.Align.CENTER)
                check.connect("toggled", self._on_tick, item.name)
                row.add_prefix(check)
                row.set_activatable_widget(check)
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _fail(self, error: Exception) -> None:
        self._error.set_description(str(error))
        self._confirm.set_sensitive(False)
        self._stack.set_visible_child_name("error")
