"""The Removal Preview dialog: a thin GTK layer over core planning."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from karmel.backends.base import SourceBackend
from karmel.core.model import CleanupKind, InstalledItem, Preview, RemovalMode
from karmel.helper.protocol import plan_from_preview
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome, OutcomeKind
from karmel.machine_facts import read_machine_facts
from karmel.ui.operation_text import cancel_state, phase_text, result_text
from karmel.ui.operation_worker import OperationWorker
from karmel.ui.preview_text import (
    CLEANUP_HEADING, DEPENDENTS_HEADING, LEFTOVERS_HEADING, ORPHANS_HEADING, cleanup_entry_text,
    cleanup_step_text, confirm_text, file_lines, leftover_text, refusal_lines, space_summary,
)
from karmel.ui.preview_worker import PreviewWorker


class PreviewDialog(Adw.Dialog):
    def __init__(self, backend: SourceBackend, item: InstalledItem,
                 inventory: Sequence[InstalledItem] = (),
                 launcher: Launcher | None = None,
                 on_removed: Callable[[], None] = lambda: None,
                 on_repair: Callable[[], None] = lambda: None):
        super().__init__(title=item.name, content_width=480, content_height=560)
        self._launcher = launcher or Launcher()
        self._on_removed = on_removed  # called when something was removed: the list is stale
        self._on_repair = on_repair  # called when the user chooses Run Repair after a broken result
        self._preview: Preview | None = None  # the Preview on screen, which Confirm sends
        self._operation: OperationWorker | None = None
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
        self._stack.add_named(self._build_operating_page(), "operating")
        self._stack.add_named(self._build_outcome_page(), "outcome")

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

    def _build_operating_page(self) -> Gtk.Widget:
        self._op_label = Gtk.Label(label=phase_text("preparing"))
        self._op_progress = Gtk.ProgressBar()
        self._op_cancel = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER)
        self._op_cancel.connect("clicked", lambda _b: self._operation and self._operation.cancel())
        self._op_reason = Gtk.Label()
        self._op_reason.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER,
                      margin_start=36, margin_end=36)
        for widget in (self._op_label, self._op_progress, self._op_cancel, self._op_reason):
            box.append(widget)
        return box

    def _build_outcome_page(self) -> Gtk.Widget:
        self._outcome = Adw.StatusPage()
        self._outcome_button = Gtk.Button(halign=Gtk.Align.CENTER)
        self._outcome_button.add_css_class("suggested-action")
        self._outcome_button.connect("clicked", lambda _b: self._on_outcome_button())
        self._outcome.set_child(self._outcome_button)
        return self._outcome

    def _build_confirm_bar(self) -> Gtk.Widget:
        self._confirm = Gtk.Button(label=_("Remove"), sensitive=False, halign=Gtk.Align.FILL)
        self._confirm.add_css_class("destructive-action")
        self._confirm.connect("clicked", lambda _b: self._start_operation())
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
        self._preview = preview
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
        self._space.set_label(space_summary(preview))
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

        Confirming runs the ticked steps after the Removal: a snap's old revisions, the APT
        steps and an AppImage's or Manual Install's launchers and icons (the left-behind step is
        not wired up yet).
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

    # -- running the Operation ---------------------------------------------------

    def _ticked_steps(self, preview: Preview) -> list[CleanupKind]:
        """The Cleanup Steps to run after the Removal: those with something to clean and still
        ticked. A step skipped for a Protected Item is sent too, so the summary can say so. The
        left-behind step is sent even with nothing found now: entries that only start dangling
        after the Removal are still cleaned."""
        return [s.kind for s in preview.cleanup_steps
                if (s.entries or s.kind is CleanupKind.LEFT_BEHIND)
                and (s.skipped or self._step_ticks.get(s.kind, True))]

    def _start_operation(self) -> None:
        """Confirm: send exactly the Preview on screen. pkexec shows the password dialog."""
        preview = self._preview
        if preview is None or preview.refused:
            return
        self._cancel_worker()
        self.set_can_close(False)  # closing now could hide a half-finished removal
        self._op_label.set_label(_("Waiting for administrator approval…"))
        self._op_cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op_reason.set_label("")
        self._op_progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher,
            plan_from_preview(preview, self._ticked_leftovers(preview), self._ticked_steps(preview)),
            on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _ticked_leftovers(self, preview: Preview) -> list[Path]:
        """The Leftover User Data left ticked on screen, which the helper moves to the Trash."""
        return [e.path for e in preview.leftover_user_data if self._leftover_ticks.get(e.path, e.ticked)]

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._set_phase(event["phase"], bool(event.get("cancellable")))
        elif event["event"] == "progress" and event.get("total"):
            self._op_progress.set_fraction(event["done"] / event["total"])

    def _set_phase(self, phase: str, cancellable: bool) -> None:
        self._op_label.set_label(phase_text(phase))
        sensitive, reason = cancel_state(cancellable)
        self._op_cancel.set_sensitive(sensitive)
        self._op_reason.set_label(reason)

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        text = result_text(outcome)
        self._outcome.set_title(text.title)
        self._outcome.set_description(text.description)
        self._outcome_next = ("replan" if text.replan else "retry" if text.retry
                              else "repair" if text.repair else "close")
        self._outcome_button.set_label(
            {"replan": _("Show the fresh preview"), "retry": _("Try again"),
             "repair": _("Run Repair"), "close": _("Close")}[self._outcome_next])
        self._stack.set_visible_child_name("outcome")
        if outcome.kind is OutcomeKind.DONE:
            self._on_removed()

    def _on_outcome_button(self) -> None:
        if self._outcome_next == "retry":
            self._start_operation()  # the same Preview, asked and approved again
        elif self._outcome_next == "replan":
            self._replan()
        elif self._outcome_next == "repair":
            self.close()
            self._on_repair()
        else:
            self.close()

    def _fail(self, error: Exception) -> None:
        self._error.set_description(str(error))
        self._confirm.set_sensitive(False)
        self._stack.set_visible_child_name("error")
