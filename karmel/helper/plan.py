"""The plan the window sends the helper on stdin (see protocol.py for the wire format around it)."""

from __future__ import annotations

import json
from dataclasses import dataclass

from karmel.core.model import RemovalMode

PLAN_VERSION = 1


@dataclass(frozen=True)
class Plan:
    action: str
    source: str
    mode: RemovalMode
    items: tuple[str, ...]
    mark_explicit: tuple[str, ...]
    fingerprint: str
    steps: tuple[str, ...] = ()  # the ticked Cleanup Steps, by wire name (STEPS[source]): the one place the choice lives
    user_data: tuple[str, ...] = ()  # ticked Leftover User Data folders, moved to the Trash
    # Snap only: the (snap, revision) pairs the ticked "old versions of other snaps" step removes.
    old_revisions: tuple[tuple[str, str], ...] = ()
    per_user: bool = False  # Flatpak only: the item lives in the user installation
    history: str = ""  # Reinstall only: the id of the History record of the removal it undoes
    restore_snapshot: bool = False  # Reinstall of a snap only: also restore snapd's backup snapshot
    # AppImage and Manual Install only: the ticked launchers, autostart entries and icons.
    cleanup_files: tuple[str, ...] = ()
    # The Left-behind Entries the Preview showed (dangling now, or left dangling by this Removal), as
    # (kind name, path, detail). The helper scans again after the Removal and only acts on those still dangling.
    left_behind: tuple[tuple[str, str, str], ...] = ()
    # The window's XDG_CURRENT_DESKTOP. The helper has no desktop session of its own, so it uses this
    # only to ADD Protected Items (the running desktop's packages); an empty one adds nothing.
    session: str = ""
    # Multi-item Removal only (source == "multi"): ((source, id_or_path, per_user), ...).
    targets: tuple[tuple[str, str, bool], ...] = ()

    def to_dict(self) -> dict:
        extra = {"user_data": list(self.user_data)} if self.user_data else {}
        if self.action == "reinstall":
            extra |= {"history": self.history, "restore_snapshot": self.restore_snapshot}
        if self.left_behind:
            extra["left_behind"] = [list(e) for e in self.left_behind]
        if self.source == "flatpak":
            extra["per_user"] = self.per_user
        if self.session:
            extra["session"] = self.session
        if self.cleanup_files:
            extra["cleanup_files"] = list(self.cleanup_files)
        if self.targets:
            extra["targets"] = [list(t) for t in self.targets]
        return {
            "version": PLAN_VERSION, "action": self.action, "source": self.source,
            "mode": self.mode.name.lower(), "items": list(self.items),
            "mark_explicit": list(self.mark_explicit), "fingerprint": self.fingerprint,
            "steps": list(self.steps), "old_revisions": [list(r) for r in self.old_revisions], **extra,
        }

    def to_line(self) -> bytes:
        return json.dumps(self.to_dict()).encode() + b"\n"
