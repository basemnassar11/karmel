"""What every Operation in the helper shares: the context it runs in, and the result and step plumbing.

main.py picks the Operation; each Operation module (snap_removal, flatpak_remove, file_items,
system_cleanup, reinstall, repair) imports from here, never from main.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from karmel.core.protected import MachineFacts
from karmel.helper.apt_system import AptSystem
from karmel.helper.channel import Channel
from karmel.helper.left_behind_cleanup import Commands, clean_left_behind
from karmel.helper.privdrop import run_as_user
from karmel.helper.protocol import Exit, Plan, StepResult
from karmel.helper.user_files import trash_paths
from karmel.history import HistoryWriter
from karmel.machine_facts import read_machine_facts

CHANGED = "The system changed since the Preview. Nothing was changed."
TRASH_NOTE = "moved to Trash; empty Trash to free it"


@dataclass(frozen=True)
class UserSide:
    """The invoking user, for per-user work (never root, never the environment's HOME)."""

    uid: int
    name: str
    home: Path
    commands: Commands = field(default_factory=Commands)  # the tools the Cleanup Steps run


@dataclass(frozen=True)
class Run:
    """Everything one Operation travels with, in one place."""

    plan: Plan
    channel: Channel
    history: HistoryWriter
    user: UserSide
    test_root: Path | None
    environ: Mapping[str, str]
    system: AptSystem

    @property
    def root(self) -> Path:
        return self.test_root or Path("/")


HISTORY_NOTE = "The History could not be written, so this Operation will not show in it."


def finish(channel: Channel, code: Exit, status: str, message: str, **fields) -> Exit:
    channel.emit("result", status=status, message=" ".join([message, *channel.notes]), **fields)
    return code


def end(run: Run, message: str, *, stopped: bool = False, space_freed: int = 0, note: str = "", **fields) -> Exit:
    """The Operation's last word. `stopped`: the user asked to stop and it did, between steps; what had
    finished stays done, the steps after it did not run, and the History says after which step."""
    history = run.history
    if stopped:
        history.finish("stopped", note, space_freed)  # stopped_after_step is the steps done so far
        fields["stopped_after"] = history.steps_done
        message = f"{message} Stopped by you after step {history.steps_done}: the steps after it did not run."
    else:
        history.finish("done", note, space_freed)
    return finish(run.channel, Exit.OK, "done", f"{message} {note}".strip(), space_freed=space_freed, **fields)


def changed(channel: Channel, history: HistoryWriter) -> Exit:
    """The system is not what the Preview showed: nothing was changed, and the History says so."""
    history.finish("abandoned", CHANGED)
    return finish(channel, Exit.NOTHING_CHANGED, "changed", CHANGED)


def step(channel: Channel, history: HistoryWriter, name: str, outcome: str = "done",
         space_freed: int = 0, reason: str = "", cleaned=(), home_folder: str = "") -> None:
    """Record a finished step on disk, then tell the window."""
    history.step(name, outcome, space_freed, home_folder, reason=reason, cleaned=cleaned)
    channel.emit("step", name=name, outcome=outcome, space_freed=space_freed, reason=reason,
                 cleaned=list(cleaned), home_folder=home_folder)


def cancelled(channel: Channel, history: HistoryWriter) -> Exit:
    history.finish("stopped")  # the user stopped it before any step (cancel is refused once changing)
    return finish(channel, Exit.NOTHING_CHANGED, "cancelled", "Cancelled. Nothing was changed.")


def machine_facts(run: Run) -> MachineFacts:
    """What the Protected Item rules need. The desktop session is the window's (as root the helper
    has none), so it can only add protections."""
    return read_machine_facts(run.root, environ={"XDG_CURRENT_DESKTOP": run.plan.session})


def run_left_behind(run: Run) -> StepResult:
    """The Left-behind Entries step, after the Removal (any Source). Like every step, it never
    changes the Removal's outcome; what it did and did not do is in the step's record."""
    user = run.user
    env = {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
           "XDG_RUNTIME_DIR": f"/run/user/{user.uid}", "XDG_DATA_HOME": str(user.home / ".local/share"),
           "LC_ALL": "C.UTF-8"}
    result = clean_left_behind(run.plan, run.root, user.home, user.uid, env, user.commands)
    step(run.channel, run.history, result.name, result.outcome, result.space_freed, result.reason, result.cleaned)
    return result


def trash_user_data(paths: list[Path], run: Run) -> tuple[list[str], list[dict]]:
    """Move the ticked Leftover User Data to the user's Trash, in a child that is the user.
    A failure is reported per folder; the Removal stays done and nothing is rolled back."""
    if not paths:
        return [], []
    user = run.user
    env = {"PATH": "/usr/bin:/bin", "HOME": str(user.home), "USER": user.name, "LOGNAME": user.name,
           "XDG_DATA_HOME": str(user.home / ".local/share"), "LC_ALL": "C.UTF-8"}
    try:
        outcomes = run_as_user(user.uid, user.home, lambda: trash_paths(paths, user.home), env)
    except Exception as error:  # the child could not drop, crashed or died: nothing was moved
        outcomes = {str(p): f"Karmel could not do this safely as you: {error}" for p in paths}
    trashed, failed = [], []
    for path, reason in outcomes.items():
        (failed.append({"path": path, "reason": reason}) if reason else trashed.append(path))
        step(run.channel, run.history, "user_data", "failed" if reason else "done", home_folder=path)
    return trashed, failed
