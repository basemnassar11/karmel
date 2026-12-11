"""The "Clean up system" dialog: the Preview of every Source's Cleanup Steps, then confirm, run and
report. A thin GTK layer; the steps, ticks and summary are the Removal's own."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gtk

from karmel.backends.base import SourceBackend
from karmel.core.model import CleanupKind, Source
from karmel.core.system_cleanup import CleanupPreview, plan_cleanup
from karmel.helper.protocol import plan_from_cleanup
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome, OutcomeKind
from karmel.machine_facts import read_machine_facts
from karmel.ui.background import BackgroundCall
from karmel.ui.cleanup_group import build_cleanup_group
from karmel.ui.cleanup_text import (
    cleanup_confirm_text, cleanup_phase_text, cleanup_result_text, cleanup_space_text, ticked_steps,
)
from karmel.ui.dialog_pages import (
    build_confirm_bar, build_operating_page, build_outcome_page, build_working_page,
    clamp_fraction, escape_markup, outcome_icon_name, set_confirm_state,
)
from karmel.ui.operation_text import cancel_state
from karmel.ui.operation_worker import OperationWorker


class CleanupDialog(Adw.Dialog):
    def __init__(self, backends: dict[Source, SourceBackend], launcher: Launcher | None = None,
                 on_cleaned: Callable[[], None] = lambda: None):
        super().__init__(title=_("Clean up system"), content_width=500, content_height=560)
        self._backends = backends
        self._launcher = launcher or Launcher()
        self._on_cleaned = on_cleaned  # the list may be stale afterwards
        self._preview: CleanupPreview | None = None  # the Preview on screen, which Confirm sends
        self._ticks: dict[CleanupKind, bool] = {}  # the user's changes to "every step ticked"
        self._operation: OperationWorker | None = None
        self._shown: list[Adw.PreferencesGroup] = []
        self._outcome_next = "close"
        self._closed = False
        self._plan_gen = 0

        self._stack = Gtk.Stack()
        working_page, _bar = build_working_page(_("Working out what can be cleaned up…"))
        self._stack.add_named(working_page, "working")
        self._stack.add_named(self._build_result_page(), "result")

        self._op = build_operating_page(cleanup_phase_text("preparing"), self._cancel_operation)
        self._stack.add_named(self._op.page, "operating")

        self._outcome, self._outcome_button = build_outcome_page(self._on_outcome_button)
        self._stack.add_named(self._outcome, "outcome")

        self._confirm_bar, self._confirm, self._reason = build_confirm_bar(
            _("Clean up system"), self._start_operation, destructive=False,
        )

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Clean up system")))

        view = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_top_bar(header)
        view.set_content(self._stack)
        view.add_bottom_bar(self._confirm_bar)
        self.set_child(view)
        self.connect("closed", lambda _d: setattr(self, "_closed", True))
        self._replan()

    # -- pages ------------------------------------------------------------

    def _build_result_page(self) -> Gtk.Widget:
        self._space = Gtk.Label(
            wrap=True, justify=Gtk.Justification.CENTER,
            margin_top=12, margin_bottom=10, margin_start=12, margin_end=12,
        )
        self._space.add_css_class("dim-label")
        self._space.add_css_class("caption")
        self._groups = Adw.PreferencesPage(vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self._space)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        box.append(self._groups)
        return box

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        self._preview = None
        self._confirm.set_sensitive(False)
        self._confirm_bar.set_visible(False)
        self._stack.set_visible_child_name("working")
        self._plan_gen += 1
        gen = self._plan_gen
        machine = read_machine_facts()
        backends = self._backends

        def work() -> CleanupPreview:  # is_available may talk to snapd: off the UI thread
            apt, snap, flatpak = (b if b and b.is_available() else None for b in (
                backends.get(Source.APT), backends.get(Source.SNAP), backends.get(Source.FLATPAK)))
            return plan_cleanup(apt, snap, flatpak, machine=machine, system_root=Path("/"), home=Path.home())

        BackgroundCall(
            work,
            on_done=lambda p: (not self._closed and gen == self._plan_gen) and self._show(p),
            on_failed=lambda e: (not self._closed and gen == self._plan_gen) and self._fail(e),
        ).start()

    def _show(self, preview: CleanupPreview) -> None:
        self._preview = preview
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []
        group = build_cleanup_group(preview.steps, self._ticks, self._refresh)
        self._groups.add(group)
        self._shown.append(group)
        self._refresh()
        self._confirm_bar.set_visible(True)
        self._stack.set_visible_child_name("result")

    def _refresh(self) -> None:
        """A tick changes what Confirm says and the estimate, never the Preview itself."""
        confirm = cleanup_confirm_text(self._preview, self._ticks)
        set_confirm_state(self._confirm, self._reason, confirm.label, confirm.sensitive, confirm.reason)
        self._space.set_label(cleanup_space_text(self._preview, self._ticks))

    def _fail(self, error: Exception) -> None:
        self._show_outcome(_("Could not work out the result"), str(error), "retry_plan",
                           icon="dialog-error-symbolic")

    # -- running the Operation ---------------------------------------------------

    def _cancel_operation(self) -> None:
        if self._operation:
            self._operation.cancel()

    def _start_operation(self) -> None:
        """Confirm: send exactly the Preview on screen. pkexec shows the password dialog."""
        preview = self._preview
        if preview is None or self._operation is not None or not cleanup_confirm_text(preview, self._ticks).sensitive:
            return
        self._confirm.set_sensitive(False)
        self.set_can_close(False)  # closing now could hide a half-finished cleanup
        self._confirm_bar.set_visible(False)
        self._op.label.set_label(_("Waiting for administrator approval…"))
        self._op.cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op.reason.set_label("")
        self._op.reason.set_visible(False)
        self._op.progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher, plan_from_cleanup(preview, ticked_steps(preview, self._ticks)),
            on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._op.label.set_label(cleanup_phase_text(event["phase"]))
            sensitive, reason = cancel_state(bool(event.get("cancellable")))
            self._op.cancel.set_sensitive(sensitive)
            self._op.reason.set_label(reason)
            self._op.reason.set_visible(bool(reason))
        elif event["event"] == "progress" and event.get("total"):
            self._op.progress.set_fraction(clamp_fraction(event["done"], event["total"]))

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        text = cleanup_result_text(outcome)
        self._show_outcome(
            text.title, text.description,
            "replan" if text.replan else "retry" if text.retry else "close",
            icon=outcome_icon_name(outcome),
        )
        if outcome.kind is OutcomeKind.DONE:
            self._on_cleaned()

    def _show_outcome(self, title: str, description: str, nxt: str,
                      *, icon: str = "dialog-information-symbolic") -> None:
        self._confirm_bar.set_visible(False)
        self._outcome.set_icon_name(icon)
        self._outcome.set_title(title)
        self._outcome.set_description(escape_markup(description))
        self._outcome_next = nxt
        self._outcome_button.set_label(
            {"replan": _("Show the fresh preview"), "retry_plan": _("Try again"),
             "retry": _("Try again"), "close": _("Close")}[nxt])
        self._stack.set_visible_child_name("outcome")

    def _on_outcome_button(self) -> None:
        if self._outcome_next == "retry":
            self._start_operation()  # the same Preview, asked and approved again
        elif self._outcome_next in ("replan", "retry_plan"):
            self._ticks.clear()
            self._replan()
        else:
            self.close()
