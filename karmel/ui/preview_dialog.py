"""The Removal Preview dialog: a thin GTK layer over core planning."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from karmel.backends.base import SourceBackend
from karmel.core.model import CleanupKind, InstalledItem, Preview, RemovalMode, Source
from karmel.helper.protocol import plan_from_preview
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome
from karmel.machine_facts import read_machine_facts
from karmel.ui.cleanup_group import build_cleanup_group
from karmel.ui.dialog_pages import (
    build_confirm_bar, build_operating_page, build_outcome_page, build_working_page,
    clamp_fraction, escape_markup, outcome_icon_name, plain_action_row, set_accessible_label,
    set_confirm_state,
)
from karmel.ui.operation_text import cancel_state, phase_text, result_text
from karmel.ui.preview_text import (
    DEPENDENTS_HEADING, LEFTOVERS_HEADING, ORPHANS_HEADING, SELECTED_HEADING, confirm_text, file_lines,
    leftover_text, preview_header, refusal_lines, space_summary,
)
from karmel.ui.preview_worker import PreviewWorker
from karmel.ui.operation_worker import OperationWorker
from karmel.ui.row_text import format_size


class PreviewDialog(Adw.Dialog):
    def __init__(self, backend: SourceBackend | Mapping[Source, SourceBackend],
                 item: InstalledItem | Sequence[InstalledItem],
                 inventory: Sequence[InstalledItem] = (),
                 launcher: Launcher | None = None,
                 on_removed: Callable[[], None] = lambda: None,
                 on_repair: Callable[[], None] = lambda: None,
                 home: Path | None = None, system_root: Path = Path("/")):
        selected = (item,) if isinstance(item, InstalledItem) else tuple(item)
        title, subtitle = preview_header(selected)
        super().__init__(title=title, content_width=500, content_height=580)
        self._launcher = launcher or Launcher()
        self._on_removed = on_removed  # called when something was removed: the list is stale
        self._on_repair = on_repair  # called when the user chooses Run Repair after a broken result
        self._preview: Preview | None = None  # the Preview on screen, which Confirm sends
        self._operation: OperationWorker | None = None
        self._backend = backend
        self._item = item if isinstance(item, InstalledItem) else selected
        self._machine = read_machine_facts()
        self._home = home or Path.home()  # where the Preview looks for Leftover User Data and entries
        self._system_root = system_root
        self._inventory = inventory
        self._leftover_ticks: dict[Path, bool] = {}  # the user's changes to the mode's defaults
        self._step_ticks: dict[CleanupKind, bool] = {}  # likewise for Cleanup Steps
        self._mode = RemovalMode.REMOVE
        self._keep: set[str] = set()  # unticked Orphaned Dependencies
        self._worker: PreviewWorker | None = None
        self._shown: list[Adw.PreferencesGroup] = []
        self._outcome_next = "close"
        self._closed = False

        self._stack = Gtk.Stack()
        working_page, progress = build_working_page(
            _("Working out what would be removed…"),
            progress=True,
            on_cancel=self._cancel_and_close,
        )
        assert progress is not None
        self._progress = progress
        self._stack.add_named(working_page, "working")
        self._stack.add_named(self._build_result_page(), "result")
        self._stack.add_named(self._build_error_page(), "error")

        self._op = build_operating_page(phase_text("preparing"), self._cancel_operation)
        self._stack.add_named(self._op.page, "operating")

        self._outcome, self._outcome_button = build_outcome_page(self._on_outcome_button)
        self._stack.add_named(self._outcome, "outcome")

        self._confirm_bar, self._confirm, self._reason = build_confirm_bar(
            _("Remove"), self._start_operation, destructive=True,
        )

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=title, subtitle=subtitle))

        view = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_top_bar(header)
        view.set_content(self._stack)
        view.add_bottom_bar(self._confirm_bar)
        self.set_child(view)

        self.connect("closed", self._on_closed)
        self._replan()

    def _on_closed(self, _dialog) -> None:
        self._closed = True
        self._cancel_worker()

    # -- pages ------------------------------------------------------------

    def _build_result_page(self) -> Gtk.Widget:
        # Start/end alignment only, so the layout mirrors in RTL.
        remove = Gtk.ToggleButton(label=_("Remove"), active=True)
        complete = Gtk.ToggleButton(label=_("Remove completely"), group=remove)
        remove.connect("toggled", self._on_mode, RemovalMode.REMOVE)
        complete.connect("toggled", self._on_mode, RemovalMode.REMOVE_COMPLETELY)
        modes = Gtk.Box(halign=Gtk.Align.CENTER)
        modes.add_css_class("linked")
        modes.append(remove)
        modes.append(complete)

        self._space = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._space.add_css_class("dim-label")
        self._space.add_css_class("caption")

        top = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=8,
            margin_top=12, margin_bottom=10, margin_start=12, margin_end=12,
        )
        top.append(modes)
        top.append(self._space)

        self._groups = Adw.PreferencesPage(vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(top)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        box.append(self._groups)
        return box

    def _build_error_page(self) -> Gtk.Widget:
        self._error = Adw.StatusPage(
            icon_name="dialog-error-symbolic",
            title=_("Could not work out the result"),
        )
        retry = Gtk.Button(label=_("Try again"))
        retry.add_css_class("suggested-action")
        retry.add_css_class("pill")
        retry.connect("clicked", lambda _b: self._replan())
        close = Gtk.Button(label=_("Close"))
        close.add_css_class("pill")
        close.connect("clicked", lambda _b: self.close())
        actions = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        actions.append(retry)
        actions.append(close)
        self._error.set_child(actions)
        return self._error

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        """Every tick or mode change re-plans; an in-flight plan is cancelled first."""
        self._cancel_worker()
        self._confirm_bar.set_visible(False)
        self._progress.set_fraction(0)
        self._stack.set_visible_child_name("working")
        worker = PreviewWorker(
            self._backend, self._item, self._mode, frozenset(self._keep), self._machine,
            inventory=self._inventory, home=self._home, system_root=self._system_root,
            on_progress=lambda d, t: self._current(worker) and self._progress.set_fraction(clamp_fraction(d, t)),
            on_done=lambda p: self._current(worker) and self._show(p),
            on_cancelled=lambda: None,
            on_failed=lambda e: self._current(worker) and self._fail(e),
        )
        self._worker = worker
        worker.start()

    def _current(self, worker: PreviewWorker) -> bool:
        return not self._closed and worker is self._worker  # a cancelled plan may still report; ignore it

    def _cancel_worker(self) -> None:
        if self._worker:
            self._worker.cancel()
            self._worker = None

    def _cancel_and_close(self) -> None:
        self._cancel_worker()
        self.close()

    def _cancel_operation(self) -> None:
        if self._operation:
            self._operation.cancel()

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
        if len(preview.selected_items) > 1:
            self._add_selected_group(preview.selected_items)
        self._add_notes(_("Karmel will not remove this"), refusal_lines(preview),
                        icon="dialog-warning-symbolic")
        self._add_notes(_("Please note"), list(preview.warnings),
                        icon="dialog-information-symbolic")
        ticked = [(i, True) for i in preview.orphaned_dependencies]
        unticked = [(i, False) for i in preview.kept_dependencies]
        self._add_group(ORPHANS_HEADING, sorted(ticked + unticked, key=lambda t: t[0].name), tickable=True)
        self._add_group(DEPENDENTS_HEADING, [(i, True) for i in preview.dependent_items], tickable=False)
        self._add_notes(_("Files"), file_lines(preview))
        self._add_leftover_group(preview)
        self._add_cleanup_group(preview)
        self._space.set_label(_("Nothing will be removed") if preview.refused else space_summary(preview))
        confirm = confirm_text(preview)
        set_confirm_state(self._confirm, self._reason, confirm.label, confirm.sensitive, confirm.reason)
        self._confirm_bar.set_visible(True)
        self._stack.set_visible_child_name("result")

    def _add_selected_group(self, items: tuple[InstalledItem, ...]) -> None:
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(SELECTED_HEADING))
        for item in items:
            group.add(plain_action_row(
                item.display_name or item.name,
                f"{item.source.label} · {format_size(item.installed_size)}", title_lines=0,
            ))
        self._groups.add(group)
        self._shown.append(group)

    def _add_leftover_group(self, preview: Preview) -> None:
        """Leftover User Data: always listed, ticked by default only under Remove completely."""
        if not preview.leftover_user_data:
            return
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(LEFTOVERS_HEADING))
        for entry in preview.leftover_user_data:
            title, subtitle = leftover_text(entry)
            row = plain_action_row(title, subtitle, title_lines=0)
            check = Gtk.CheckButton(active=self._leftover_ticks.get(entry.path, entry.ticked),
                                    valign=Gtk.Align.CENTER)
            set_accessible_label(check, title)
            check.connect("toggled", lambda c, p=entry.path: self._leftover_ticks.__setitem__(p, c.get_active()))
            row.add_prefix(check)
            row.set_activatable_widget(check)
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _add_cleanup_group(self, preview: Preview) -> None:
        if not preview.cleanup_steps:
            return
        group = build_cleanup_group(preview.cleanup_steps, self._step_ticks)
        self._groups.add(group)
        self._shown.append(group)

    def _clear_groups(self) -> None:
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []

    def _add_notes(self, title: str, lines: list[str], *, icon: str = "") -> None:
        if not lines:
            return
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(title))
        for line in lines:
            row = plain_action_row(line, title_lines=0)
            if icon:
                row.add_prefix(Gtk.Image(icon_name=icon, valign=Gtk.Align.CENTER))
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    def _add_group(self, title: str, rows: list, *, tickable: bool) -> None:
        if not rows:
            return
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(title))
        for item, ticked in rows:
            label = item.display_name or item.name
            row = plain_action_row(label, format_size(item.installed_size), title_lines=0)
            if tickable:
                check = Gtk.CheckButton(active=ticked, valign=Gtk.Align.CENTER)
                set_accessible_label(check, label)
                check.connect("toggled", self._on_tick, item.name)
                row.add_prefix(check)
                row.set_activatable_widget(check)
            group.add(row)
        self._groups.add(group)
        self._shown.append(group)

    # -- running the Operation ---------------------------------------------------

    def _ticked_steps(self, preview: Preview) -> list[CleanupKind]:
        return [s.kind for s in preview.cleanup_steps
                if s.entries and (s.skipped or self._step_ticks.get(s.kind, True))]

    def _start_operation(self) -> None:
        """Confirm: send exactly the Preview on screen. pkexec shows the password dialog."""
        preview = self._preview
        if preview is None or preview.refused or self._operation is not None:
            return
        self._confirm.set_sensitive(False)
        self._cancel_worker()
        self.set_can_close(False)  # closing now could hide a half-finished removal
        self._confirm_bar.set_visible(False)
        self._op.label.set_label(_("Waiting for administrator approval…"))
        self._op.cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op.reason.set_label("")
        self._op.reason.set_visible(False)
        self._op.progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher,
            plan_from_preview(preview, self._ticked_leftovers(preview), self._ticked_steps(preview)),
            on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _ticked_leftovers(self, preview: Preview) -> list[Path]:
        return [e.path for e in preview.leftover_user_data if self._leftover_ticks.get(e.path, e.ticked)]

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._set_phase(event["phase"], bool(event.get("cancellable")))
        elif event["event"] == "progress" and event.get("total"):
            self._op.progress.set_fraction(clamp_fraction(event["done"], event["total"]))

    def _set_phase(self, phase: str, cancellable: bool) -> None:
        self._op.label.set_label(phase_text(phase))
        sensitive, reason = cancel_state(cancellable)
        self._op.cancel.set_sensitive(sensitive)
        self._op.reason.set_label(reason)
        self._op.reason.set_visible(bool(reason))

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        self._confirm_bar.set_visible(False)
        text = result_text(outcome)
        self._outcome.set_icon_name(outcome_icon_name(outcome))
        self._outcome.set_title(text.title)
        self._outcome.set_description(escape_markup(text.description))
        self._outcome_next = ("replan" if text.replan else "retry" if text.retry
                              else "repair" if text.repair else "close")
        self._outcome_button.set_label(
            {"replan": _("Show the fresh preview"), "retry": _("Try again"),
             "repair": _("Run Repair"), "close": _("Close")}[self._outcome_next])
        self._stack.set_visible_child_name("outcome")
        if not outcome.nothing_changed:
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
        self._confirm_bar.set_visible(False)
        self._error.set_description(escape_markup(str(error)))
        self._confirm.set_sensitive(False)
        self._stack.set_visible_child_name("error")
