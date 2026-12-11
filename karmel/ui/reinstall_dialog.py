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
from karmel.ui.operation_text import cancel_state
from karmel.ui.operation_worker import OperationWorker
from karmel.ui.reinstall_text import (
    SNAPSHOT_LABEL, reinstall_confirm_text, reinstall_phase_text, reinstall_result_text, reinstall_sections,
)

_BACKENDS = {Source.APT.wire: AptBackend, Source.SNAP.wire: SnapBackend, Source.FLATPAK.wire: FlatpakBackend}


class ReinstallDialog(Adw.Dialog):
    def __init__(self, entry: HistoryEntry, launcher: Launcher | None = None,
                 on_reinstalled: Callable[[], None] = lambda: None):
        super().__init__(title=_("Reinstall {name}").format(name=display_name(entry)),
                         content_width=480, content_height=520)
        self._entry = entry
        self._launcher = launcher or Launcher()
        self._on_reinstalled = on_reinstalled  # the item list is stale afterwards
        self._preview: ReinstallPreview | None = None  # the Preview on screen, which Confirm sends
        self._operation: OperationWorker | None = None
        self._shown: list[Gtk.Widget] = []

        self._stack = Gtk.Stack()
        self._stack.add_named(self._build_working_page(), "working")
        self._stack.add_named(self._build_result_page(), "result")
        self._stack.add_named(self._build_operating_page(), "operating")
        self._stack.add_named(self._build_outcome_page(), "outcome")

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(self._stack)
        view.add_bottom_bar(self._build_confirm_bar())
        self.set_child(view)
        self._replan()

    # -- pages ------------------------------------------------------------

    def _build_working_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER)
        box.append(Gtk.Spinner(spinning=True, width_request=32, height_request=32))
        box.append(Gtk.Label(label=_("Checking what its Source offers now…")))
        return box

    def _build_result_page(self) -> Gtk.Widget:
        self._groups = Adw.PreferencesPage()
        self._snapshot = Adw.SwitchRow(title=SNAPSHOT_LABEL, active=True)  # offered only for a snap with a backup
        self._snapshot_group = Adw.PreferencesGroup()
        self._snapshot_group.add(self._snapshot)
        return Gtk.ScrolledWindow(child=self._groups, vexpand=True)

    def _build_operating_page(self) -> Gtk.Widget:
        self._op_label = Gtk.Label(label=reinstall_phase_text("preparing"))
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
        self._confirm = Gtk.Button(label=_("Reinstall"), sensitive=False)
        self._confirm.add_css_class("suggested-action")
        self._confirm.connect("clicked", lambda _b: self._start_operation())
        self._reason = Gtk.Label(wrap=True)
        self._reason.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(self._confirm)
        box.append(self._reason)
        return box

    # -- planning -----------------------------------------------------------

    def _replan(self) -> None:
        self._preview = None
        self._confirm.set_sensitive(False)
        self._stack.set_visible_child_name("working")
        backend = _BACKENDS[self._entry.source]() if self._entry.source in _BACKENDS else None
        BackgroundCall(lambda: plan_reinstall(self._entry, backend),
                       on_done=self._show, on_failed=self._fail).start()

    def _show(self, preview: ReinstallPreview) -> None:
        self._preview = preview
        for group in self._shown:
            self._groups.remove(group)
        self._shown = []
        for heading, lines in reinstall_sections(preview):
            group = Adw.PreferencesGroup(title=heading)
            for line in lines:
                group.add(Adw.ActionRow(title=GLib.markup_escape_text(line), title_lines=0))
            self._groups.add(group)
            self._shown.append(group)
        self._groups.add(self._snapshot_group)  # last
        self._shown.append(self._snapshot_group)
        self._snapshot_group.set_visible(preview.snapshot_offered and not preview.refused)
        self._snapshot.set_active(True)
        confirm = reinstall_confirm_text(preview)
        self._confirm.set_label(confirm.label)
        self._confirm.set_sensitive(confirm.sensitive)
        self._reason.set_label(confirm.reason)
        self._stack.set_visible_child_name("result")

    def _fail(self, error: Exception) -> None:
        self._show_outcome(_("Could not work out the result"), str(error), "close")

    # -- running the Operation ---------------------------------------------------

    def _start_operation(self) -> None:
        """Confirm: send exactly the Preview on screen. pkexec shows the password dialog."""
        preview = self._preview
        if preview is None or preview.refused:
            return
        plan = plan_from_reinstall(preview, restore_snapshot=self._snapshot.get_active())
        self.set_can_close(False)  # closing now could hide a half-finished installation
        self._op_label.set_label(_("Waiting for administrator approval…"))
        self._op_cancel.set_sensitive(False)  # the password dialog has its own Cancel
        self._op_reason.set_label("")
        self._op_progress.set_fraction(0)
        self._stack.set_visible_child_name("operating")
        self._operation = OperationWorker(
            self._launcher, plan, on_event=self._on_operation_event, on_done=self._on_operation_done)
        self._operation.start()

    def _on_operation_event(self, event: dict) -> None:
        if event["event"] == "phase":
            self._op_label.set_label(reinstall_phase_text(event["phase"]))
            sensitive, reason = cancel_state(bool(event.get("cancellable")))
            self._op_cancel.set_sensitive(sensitive)
            self._op_reason.set_label(reason)
        elif event["event"] == "progress" and event.get("total"):
            self._op_progress.set_fraction(event["done"] / event["total"])

    def _on_operation_done(self, outcome: Outcome) -> None:
        self._operation = None
        self.set_can_close(True)
        text = reinstall_result_text(outcome)
        self._show_outcome(text.title, text.description,
                           "replan" if text.replan else "retry" if text.retry else "close")
        if not outcome.nothing_changed:  # even a failed installation may have changed things
            self._on_reinstalled()

    def _show_outcome(self, title: str, description: str, nxt: str) -> None:
        self._outcome.set_title(title)
        self._outcome.set_description(description)
        self._outcome_next = nxt
        self._outcome_button.set_label(
            {"replan": _("Show the fresh preview"), "retry": _("Try again"), "close": _("Close")}[nxt])
        self._stack.set_visible_child_name("outcome")

    def _on_outcome_button(self) -> None:
        if self._outcome_next == "retry":
            self._start_operation()  # the same Preview, asked and approved again
        elif self._outcome_next == "replan":
            self._replan()
        else:
            self.close()
