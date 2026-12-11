"""The window-side launcher: start the helper through pkexec, send the plan, read its progress.

Runs the blocking work, so call run() from a worker thread. It knows nothing of GTK.
pkexec exits 126 when the password dialog is dismissed and 127 when authentication
fails, the user is not an administrator, or pkexec itself errors; the helper never
uses those codes (see helper/protocol.py), so both mean nothing ran.
"""

from __future__ import annotations

import dataclasses
import enum
import json
import os
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from karmel.helper.protocol import Exit, Plan, StepResult
from karmel.i18n import _

HELPER_PATH = "/usr/libexec/karmel/karmel-helper"
PKEXEC_DISMISSED = 126
PKEXEC_NOT_AUTHORIZED = 127


class OutcomeKind(enum.Enum):
    DONE = "done"
    DISMISSED = "dismissed"  # the password dialog was closed
    NOT_AUTHORIZED = "not authorized"  # wrong password, or not an administrator
    UNAVAILABLE = "unavailable"  # pkexec could not be started
    REFUSED = "refused"  # the helper would not accept the plan
    CHANGED = "changed"  # the system changed since the Preview: preview again
    CANCELLED = "cancelled"
    LOCK_BUSY = "lock busy"  # another program is installing or removing software
    FAILED = "failed"
    INTERRUPTED = "interrupted"  # stopped part way through
    BROKEN = "broken"  # the package system needs Repair before it can change; nothing was changed


# Nothing was changed on the machine.
_NOTHING_CHANGED = {
    OutcomeKind.DISMISSED, OutcomeKind.NOT_AUTHORIZED, OutcomeKind.UNAVAILABLE,
    OutcomeKind.REFUSED, OutcomeKind.CHANGED, OutcomeKind.CANCELLED, OutcomeKind.LOCK_BUSY,
    OutcomeKind.BROKEN,
}
_BY_STATUS = {
    "done": OutcomeKind.DONE, "refused": OutcomeKind.REFUSED, "changed": OutcomeKind.CHANGED,
    "cancelled": OutcomeKind.CANCELLED, "lock_busy": OutcomeKind.LOCK_BUSY,
    "failed": OutcomeKind.FAILED, "interrupted": OutcomeKind.INTERRUPTED,
    "broken": OutcomeKind.BROKEN,
}


@dataclass(frozen=True)
class Outcome:
    kind: OutcomeKind
    message: str = ""
    state: str = ""  # where the system stands after a failure
    code: str = ""  # the helper's stable reason code for `message`, which the window translates (ui/reasons.py)
    params: dict = field(default_factory=dict)
    space_freed: int = 0
    removed: tuple[str, ...] = ()
    steps: tuple[StepResult, ...] = ()  # the Cleanup Steps that followed a Removal
    trashed: tuple[str, ...] = ()  # Leftover User Data folders moved to the Trash
    trash_failed: tuple[str, ...] = ()  # folders it could not move
    installed: tuple[str, ...] = ()  # a Reinstall: what went back on the machine
    restored: bool = False  # a snap Reinstall: the backup snapshot was restored
    files_trashed: tuple[str, ...] = ()  # an AppImage, launchers and icons moved to the Trash
    files_failed: tuple[str, ...] = ()  # launchers and icons it could not remove (the item itself went)
    stopped_after: int = 0  # the user stopped it between steps: how many had finished (0: it ran to the end)

    @property
    def nothing_changed(self) -> bool:
        return self.kind in _NOTHING_CHANGED


class Launcher:
    def __init__(
        self,
        pkexec: str = "pkexec",
        helper: tuple[str, ...] = (HELPER_PATH,),
        env: Mapping[str, str] | None = None,
    ):
        # pkexec and helper are arguments so tests can use a fake pkexec and the helper in test mode.
        self._pkexec = pkexec
        self._helper = helper
        self._env = env
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._cancellable = False

    def run(self, plan: Plan, on_event: Callable[[dict], None] | None = None) -> Outcome:
        """Ask for approval, run the helper with the plan, and report how it ended.

        on_event gets each JSON-line event (phase, progress) on this thread.
        """
        plan = dataclasses.replace(plan, session=plan.session or os.environ.get("XDG_CURRENT_DESKTOP", ""))  # for the Protected Items
        argv = [self._pkexec, "--disable-internal-agent", *self._helper, plan.action]
        with tempfile.TemporaryFile() as errors:
            try:
                proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=errors, env=self._env)
            except OSError:
                return Outcome(OutcomeKind.UNAVAILABLE, _(
                    "Karmel could not ask for administrator approval, so nothing changed."))
            with self._lock:
                self._proc, self._cancellable = proc, False
                self._send(plan.to_line())  # stdin stays open for a cancel request
            result, events = None, []
            for line in proc.stdout:
                event = _parse(line)
                if event is None:
                    continue
                events.append(event)
                if event["event"] == "phase":
                    self._cancellable = bool(event.get("cancellable"))
                elif event["event"] == "result":
                    result = event
                if on_event:
                    on_event(event)
            code = proc.wait()
            with self._lock:
                self._proc, self._cancellable = None, False
            try:
                proc.stdin.close()
            except OSError:
                pass
            errors.seek(0)
            detail = errors.read()[-500:].decode(errors="replace")
        return _outcome(code, result, detail)

    def cancel(self) -> bool:
        """Ask the helper to stop. Only possible before the system starts changing."""
        with self._lock:
            if self._proc is None or not self._cancellable:
                return False
            return self._send(b'{"cancel": true}\n')

    def _send(self, data: bytes) -> bool:
        try:
            self._proc.stdin.write(data)
            self._proc.stdin.flush()
        except (OSError, ValueError):  # it already exited
            return False
        return True


def _parse(line: bytes) -> dict | None:
    try:
        event = json.loads(line)
    except (ValueError, RecursionError):
        return None  # not ours: ignore
    return event if isinstance(event, dict) and isinstance(event.get("event"), str) else None


def _outcome(code: int, result: dict | None, detail: str) -> Outcome:
    if code == PKEXEC_DISMISSED:
        return Outcome(OutcomeKind.DISMISSED, _(
            "The password dialog was dismissed, so nothing changed."))
    if code == PKEXEC_NOT_AUTHORIZED:
        return Outcome(OutcomeKind.NOT_AUTHORIZED, _(
            "Administrator approval was not given (the password was wrong or this account "
            "is not an administrator), so nothing changed."))
    kind = _BY_STATUS.get(result.get("status")) if result else None
    if kind is OutcomeKind.DONE and code == Exit.OK:
        return Outcome(
            kind, result.get("message", ""), space_freed=_int(result.get("space_freed")),
            removed=tuple(n for n in result.get("removed", []) if isinstance(n, str)),
            installed=tuple(n for n in result.get("installed", []) if isinstance(n, str)),
            restored=result.get("restored") is True,
            steps=tuple(r for d in result.get("steps") or [] if isinstance(d, dict)
                        and (r := StepResult.from_dict(d))),
            trashed=tuple(p for p in result.get("trashed", []) if isinstance(p, str)),
            trash_failed=_paths(result.get("user_data_failed", [])),
            files_trashed=tuple(p for p in result.get("files_trashed", []) if isinstance(p, str)),
            files_failed=_paths(result.get("files_failed", [])), stopped_after=_int(result.get("stopped_after")))
    if kind is not None and kind is not OutcomeKind.DONE and code != Exit.OK:
        return Outcome(kind, str(result.get("message", "")), state=str(result.get("state", "")),
                       code=str(result.get("reason_code", "")),
                       removed=tuple(n for n in result.get("removed", []) if isinstance(n, str)),
                       params={str(k): str(v) for k, v in p.items()} if isinstance(p := result.get("reason_params"), dict) else {})
    # No result line, or one that contradicts the exit code: say what is known, not a guess.
    return Outcome(OutcomeKind.FAILED, _("The helper stopped without a clear result. {detail}").format(
        detail=detail.strip()), state=_("The state of the software is unknown. Run Repair to check it."))


def _paths(failures) -> tuple[str, ...]:
    """The paths in a result's list of {"path", "reason"} failures."""
    return tuple(f["path"] for f in failures if isinstance(f, dict) and isinstance(f.get("path"), str))


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
