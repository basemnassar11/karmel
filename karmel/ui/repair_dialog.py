"""The Repair Preview dialog: what Repair would do, then confirm, run and report. A thin GTK layer."""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, GLib, Gtk

from karmel.backends.apt_repair import simulate_repair
from karmel.core.repair import RepairPreview, plan_repair
from karmel.helper.protocol import plan_from_repair
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome
from karmel.machine_facts import read_machine_facts
from karmel.ui.background import BackgroundCall
from karmel.ui.dialog_pages import (
    build_confirm_bar, build_operating_page, build_outcome_page, build_working_page,
    clamp_fraction, escape_markup, outcome_icon_name, plain_action_row, set_confirm_state,
)
from karmel.ui.operation_text import cancel_state
from karmel.ui.operation_worker import OperationWorker
from karmel.ui.repair_text import (
    repair_confirm_text, repair_phase_text, repair_result_text, repair_sections,
)


class RepairDialog(Adw.Dialog):
    def __init__(self, launcher: Launcher | None = None,
                 on_repaired: Callable[[], None] = lambda: None):
        super().__init__(title=_("Repair"), content_width=480, content_height=520)
        self._launcher = launcher or Launcher()
        self._on_repaired = on_repaired  # the package list may be stale afterwards
        self._preview: RepairPreview | None = None  # the Preview on screen, which Confirm sends
        self._operation: OperationWorker | None = None
        self._shown: list[Adw.PreferencesGroup] = []
        self._outcome_next = "close"
        self._closed = False
        self._plan_gen = 0

        self._stack = Gtk.Stack()
        working_page, _bar = build_working_page(_("Working out what Repair would do…"))
        self._stack.add_named(working_page, "working")
        self._groups = Adw.PreferencesPage(vexpand=True)
        self._stack.add_named(self._groups, "result")
        self._stack.add_named(self._build_clean_page(), "clean")

        self._op = build_operating_page(repair_phase_text("preparing"), self._cancel_operation)
        self._stack.add_named(self._op.page, "operating")

        self._outcome, self._outcome_button = build_outcome_page(self._on_outcome_button)
        self._stack.add_named(self._outcome, "outcome")

        self._confirm_bar, self._confirm, self._reason = build_confirm_bar(
            _("Run Repair"), self._start_operation, destructive=False,
        )

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=_("Repair")))

        view = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_top_bar(header)
        view.set_content(self._stack)
        view.add_bottom_bar(self._confirm_bar)
        self.set_child(view)
        self.connect("closed", lambda _d: setattr(self, "_closed", True))
        self._replan()

    def _build_clean_page(self) -> Gtk.Widget:
        page = Adw.StatusPage(
            icon_name="emblem-ok-symbolic",
            title=_("No Repair Needed"),
            description=_("All installed packages and dependencies are in good order."),
        )
        close = Gtk.Button(label=_("Close"), halign=Gtk.Align.CENTER)
        close.add_css_class("pill")
        close.connect("clicked", lambda _b: self.close())
        page.set_child(close)
        return page

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        self._preview = None
        self._confirm.set_sensitive(False)
        self._confirm_bar.set_visible(False)
        self._stack.set_visible_child_name("working")
        self._plan_gen += 1
        gen = self._plan_gen
        machine = read_machine_facts()
        BackgroundCall(
            lambda: plan_repair(simulate_repair("/"), machine),
            on_done=lambda p: (not self._closed and gen == self._plan_gen) and self._show(p),
            on_failed=lambda e: (not self._closed and gen == self._plan_gen) and self._fail(e),
        ).start()

    def _show(self, preview: RepairPreview) -> None:
        self._preview = preview
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []
        sections = repair_sections(preview)
        if not sections:
            self._confirm_bar.set_visible(False)
            self._stack.set_visible_child_name("clean")
            return
        for heading, lines in sections:
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(heading))
            for line in lines:
                group.add(plain_action_row(line, title_lines=0))
            self._groups.add(group)
            self._shown.append(group)
        confirm = repair_confirm_text(preview)
        set_confirm_state(self._confirm, self._reason, confirm.label, confirm.sensitive, confirm.reason)
        self._confirm_bar.set_visible(True)
        self._stack.set_visible_child_name("result")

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
        if preview is None or self._operation is not None or preview.refused or not preview.simulation.needed:
            return
        self._confirm.set_sensitive(False)
        self.set_can_close(False)  # closing now could hide a half-finished repair
        self._confirm_bar.set_visible(False)
        self._op.label.set_label(_("Waiting for administrator approval…"))
        self._op.cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op.reason.set_label("")
        self._op.reason.set_visible(False)
        self._op.progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher, plan_from_repair(preview),
            on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._op.label.set_label(repair_phase_text(event["phase"]))
            sensitive, reason = cancel_state(bool(event.get("cancellable")))
            self._op.cancel.set_sensitive(sensitive)
            self._op.reason.set_label(reason)
            self._op.reason.set_visible(bool(reason))
        elif event["event"] == "progress" and event.get("total"):
            self._op.progress.set_fraction(clamp_fraction(event["done"], event["total"]))

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        text = repair_result_text(outcome)
        self._show_outcome(
            text.title, text.description,
            "replan" if text.replan else "retry" if text.retry else "close",
            icon=outcome_icon_name(outcome),
        )
        if not outcome.nothing_changed:  # even a failed repair may have changed packages
            self._on_repaired()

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
            self._replan()
        else:
            self.close()
