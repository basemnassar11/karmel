"""The History: a machine-wide JSON-lines file of every Operation (GLOSSARY.md).

The helper (as root) appends one line per record and fsyncs it, so a record that was
written survives a crash or a kill. Two record kinds share an Operation id:
  {"record": "step", ...}       one per completed step
  {"record": "operation", ...}  "running" when the system starts to change, then the
                                final status ("done", "failed", "stopped", or "abandoned" and
                                "refused" for an Operation that changed nothing)
read_history merges them. An Operation whose last record is "running" was cut off
(the helper was killed, or the machine lost power) and reads as "interrupted".
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

HISTORY_PATH = Path("/var/lib/karmel/history.jsonl")


def history_path(test_root: Path | None) -> Path:
    return test_root / HISTORY_PATH.relative_to("/") if test_root else HISTORY_PATH


@dataclass(frozen=True)
class HistoryUser:
    uid: int
    name: str


@dataclass(frozen=True)
class HistoryStep:
    name: str  # "keep", "remove", or a Cleanup Step's name
    outcome: str  # "done", "failed" or "skipped"
    space_freed: int = 0  # bytes, measured
    home_folder: str = ""  # a folder in a user's home this step touched; "" for none
    reason: str = ""  # why a step failed or was skipped
    cleaned: tuple[str, ...] = ()  # what the step took, e.g. each Left-behind Entry


@dataclass(frozen=True)
class HistoryEntry:
    id: str
    kind: str  # the Operation kind: remove, cleanup, reinstall, repair
    time: datetime
    user: HistoryUser
    items: tuple[str, ...]
    orphaned_dependencies: tuple[str, ...]
    steps: tuple[HistoryStep, ...]
    status: str  # done, failed, stopped, abandoned, refused or interrupted
    reason: str = ""
    stopped_after_step: int = 0
    space_freed: int = 0
    source: str = ""  # the Source's wire name (apt, snap, flatpak...); "" in a record that did not say
    # Facts the Operation read about its item, for a later Reinstall: version, build, channel, origin...
    details: dict = field(default_factory=dict)
    # Multi-item Removals store per-item {item, source, details} records here for individual Reinstall.
    item_details: tuple[dict, ...] = ()

    @property
    def home_folders(self) -> tuple[str, ...]:
        return tuple(s.home_folder for s in self.steps if s.home_folder)


class HistoryWriter:
    """Appends one Operation's records. A History that cannot be written never stops the
    Operation (the system is more important than its log), but `failed` says so."""

    def __init__(self, path: Path, kind: str, user: HistoryUser, items: tuple[str, ...], source: str = "",
                 on_failure=None):
        self._path = path
        self._on_failure = on_failure  # called once, the first time a record cannot be written
        self._base = {"operation": uuid.uuid4().hex, "kind": kind, "uid": user.uid,
                      "user": user.name, "items": list(items), "source": source}
        self.orphaned: list[str] = []
        self.details: dict = {}  # what the Operation read about its item; kept on every record
        self.item_details: list[dict] = []  # per-item metadata for multi-item Removals
        self.steps_done = 0
        self.failed = False

    def begin(self) -> None:
        self._append("operation", status="running")

    def step(self, name: str, outcome: str = "done", space_freed: int = 0,
             home_folder: str = "", reason: str = "", cleaned=()) -> None:
        self.steps_done += 1
        self._append("step", name=name, outcome=outcome, space_freed=space_freed,
                     home_folder=home_folder, reason=reason, cleaned=list(cleaned))

    def finish(self, status: str, reason: str = "", space_freed: int = 0) -> None:
        self._append("operation", status=status, reason=reason, space_freed=space_freed,
                     stopped_after_step=self.steps_done)

    def _append(self, record: str, **fields) -> None:
        extra = {"item_details": self.item_details} if self.item_details else {}
        line = json.dumps({"record": record, **self._base, "orphaned_dependencies": self.orphaned,
                           "details": self.details, **extra,
                           "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           **fields}) + "\n"
        try:
            self._path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
            try:
                os.fchmod(fd, 0o644)  # readable by all users whatever the umask
                os.write(fd, line.encode())  # one write: O_APPEND keeps lines whole
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            if not self.failed and self._on_failure:
                self._on_failure()
            self.failed = True


def read_history(path: Path = HISTORY_PATH) -> list[HistoryEntry]:
    """Every recorded Operation, oldest first. Unreadable lines (a write torn by a crash)
    are skipped; a missing file is an empty History."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    entries: dict[str, dict] = {}
    for line in text.splitlines():
        try:
            rec = json.loads(line)
            op, kind = rec["operation"], rec["record"]
            entry = entries.setdefault(op, {"steps": []})
            if kind == "step":
                entry["steps"].append(HistoryStep(
                    rec["name"], rec["outcome"], rec["space_freed"], rec["home_folder"],
                    rec.get("reason", ""), tuple(rec.get("cleaned", ()))))
            else:
                entry.update(rec)  # the last operation record wins
            entry.setdefault("first", rec)
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
    result = []
    for op, entry in entries.items():
        try:
            first = entry["first"]
            status = entry.get("status", "running")
            result.append(HistoryEntry(
                id=op, kind=first["kind"], time=datetime.fromisoformat(first["time"]),
                user=HistoryUser(first["uid"], first["user"]), items=tuple(first["items"]),
                orphaned_dependencies=tuple(entry["orphaned_dependencies"]),
                steps=tuple(entry["steps"]),
                status="interrupted" if status == "running" else status,
                reason=entry.get("reason", ""),
                stopped_after_step=entry.get("stopped_after_step", 0),
                space_freed=entry.get("space_freed", 0),
                source=first.get("source", ""),
                details=d if isinstance(d := entry.get("details", {}), dict) else {},
                item_details=tuple(x for x in entry.get("item_details", ()) if isinstance(x, dict))))
        except (ValueError, KeyError, TypeError):
            continue
    return result
