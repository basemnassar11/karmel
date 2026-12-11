"""The Reinstall Preview dialog: what putting a removed item back would do, then confirm, run, report.

A thin GTK layer over core/reinstall.py, modelled on the Repair dialog. Reading what the Source
offers (the store, a remote, the repositories) runs off the UI thread.
"""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, GLib, Gtk

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import Source
from karmel.core.reinstall import ReinstallPreview, display_name, plan_reinstall
from karmel.helper.protocol_reinstall import plan_from_reinstall
from karmel.history import HistoryEntry
from karmel.i18n import _
from karmel.launcher import Launcher, Outcome
from karmel.ui.background import BackgroundCall
from karmel.ui.dialog_pages import (
    build_confirm_bar, build_operating_page, build_outcome_page, build_working_page,
    clamp_fraction, escape_markup, outcome_icon_name, plain_action_row, set_confirm_state,
)
from karmel.ui.operation_text import cancel_state
from karmel.ui.operation_worker import OperationWorker
from karmel.ui.reinstall_text import (
    SNAPSHOT_LABEL, reinstall_confirm_text, reinstall_phase_text, reinstall_result_text, reinstall_sections,
)

_BACKENDS = {Source.APT.wire: AptBackend, Source.SNAP.wire: SnapBackend, Source.FLATPAK.wire: FlatpakBackend}


class ReinstallDialog(Adw.Dialog):
    def __init__(self, entry: HistoryEntry, launcher: Launcher | None = None,
                 on_reinstalled: Callable[[], None] = lambda: None):
        title = _("Reinstall {name}").format(name=display_name(entry))
        super().__init__(title=title, content_width=480, content_height=520)
        self._entry = entry
        self._launcher = launcher or Launcher()
        self._on_reinstalled = on_reinstalled  # the item list is stale afterwards
        self._preview: ReinstallPreview | None = None  # the Preview on screen, which Confirm sends
        self._operation: OperationWorker | None = None
        self._shown: list[Gtk.Widget] = []
        self._outcome_next = "close"
        self._closed = False
        self._plan_gen = 0

        self._stack = Gtk.Stack()
        working_page, _bar = build_working_page(_("Checking what its Source offers now…"))
        self._stack.add_named(working_page, "working")
        self._stack.add_named(self._build_result_page(), "result")

        self._op = build_operating_page(reinstall_phase_text("preparing"), self._cancel_operation)
        self._stack.add_named(self._op.page, "operating")

        self._outcome, self._outcome_button = build_outcome_page(self._on_outcome_button)
        self._stack.add_named(self._outcome, "outcome")

        self._confirm_bar, self._confirm, self._reason = build_confirm_bar(
            _("Reinstall"), self._start_operation, destructive=False,
        )

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=title))

        view = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        view.add_top_bar(header)
        view.set_content(self._stack)
        view.add_bottom_bar(self._confirm_bar)
        self.set_child(view)
        self.connect("closed", lambda _d: setattr(self, "_closed", True))
        self._replan()

    # -- pages ------------------------------------------------------------

    def _build_result_page(self) -> Gtk.Widget:
        self._groups = Adw.PreferencesPage(vexpand=True)
        self._snapshot = Adw.SwitchRow(title=SNAPSHOT_LABEL, active=True)  # offered only for a snap with a backup
        self._snapshot_group = Adw.PreferencesGroup()
        self._snapshot_group.add(self._snapshot)
        return self._groups

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        self._preview = None
        self._confirm.set_sensitive(False)
        self._confirm_bar.set_visible(False)
        self._stack.set_visible_child_name("working")
        self._plan_gen += 1
        gen = self._plan_gen
        backend = _BACKENDS[self._entry.source]() if self._entry.source in _BACKENDS else None
        BackgroundCall(
            lambda: plan_reinstall(self._entry, backend),
            on_done=lambda p: (not self._closed and gen == self._plan_gen) and self._show(p),
            on_failed=lambda e: (not self._closed and gen == self._plan_gen) and self._fail(e),
        ).start()

    def _show(self, preview: ReinstallPreview) -> None:
        self._preview = preview
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []
        for heading, lines in reinstall_sections(preview):
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(heading))
            for line in lines:
                group.add(plain_action_row(line, title_lines=0))
            self._groups.add(group)
            self._shown.append(group)
        self._groups.add(self._snapshot_group)  # last
        self._shown.append(self._snapshot_group)
        self._snapshot_group.set_visible(preview.snapshot_offered and not preview.refused)
        self._snapshot.set_active(True)
        confirm = reinstall_confirm_text(preview)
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
        if preview is None or self._operation is not None or preview.refused:
            return
        self._confirm.set_sensitive(False)
        plan = plan_from_reinstall(preview, restore_snapshot=self._snapshot.get_active())
        self.set_can_close(False)  # closing now could hide a half-finished installation
        self._confirm_bar.set_visible(False)
        self._op.label.set_label(_("Waiting for administrator approval…"))
        self._op.cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op.reason.set_label("")
        self._op.reason.set_visible(False)
        self._op.progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher, plan, on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._op.label.set_label(reinstall_phase_text(event["phase"]))
            sensitive, reason = cancel_state(bool(event.get("cancellable")))
            self._op.cancel.set_sensitive(sensitive)
            self._op.reason.set_label(reason)
            self._op.reason.set_visible(bool(reason))
        elif event["event"] == "progress" and event.get("total"):
            self._op.progress.set_fraction(clamp_fraction(event["done"], event["total"]))

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        text = reinstall_result_text(outcome)
        self._show_outcome(
            text.title, text.description,
            "replan" if text.replan else "retry" if text.retry else "close",
            icon=outcome_icon_name(outcome),
        )
        if not outcome.nothing_changed:  # even a failed installation may have changed things
            self._on_reinstalled()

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
