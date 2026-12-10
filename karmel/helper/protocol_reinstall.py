"""A Reinstall's plan on the wire: the plan the window builds from its Preview, and the checks the
helper puts it through first. Split from protocol.py, whose checks it uses; the plan names one item
and the History record of the removal it undoes, and nothing else."""

from __future__ import annotations

import re

from karmel.core.model import RemovalMode
from karmel.core.reinstall import ReinstallPreview
from karmel.helper.plan import Plan
from karmel.helper.plan_fields import PlanRejected, _fingerprint, _names, _refs

HISTORY_ID_RE = re.compile(r"[0-9a-f]{32}")  # an Operation's id in the History


def plan_from_reinstall(preview: ReinstallPreview, restore_snapshot: bool = False) -> Plan:
    """The plan for a confirmed Reinstall: the one item the History named, the fingerprint of
    what the Source offered, and whether the user ticked restoring the backup snapshot."""
    entry = preview.entry
    if preview.refused:
        raise ValueError("a refused Reinstall never reaches the helper")
    return Plan("reinstall", entry.source, RemovalMode.REMOVE, entry.items, (), preview.fingerprint,
                per_user=entry.source == "flatpak" and bool(entry.details.get("per_user")),
                history=entry.id, restore_snapshot=restore_snapshot and preview.snapshot_offered)


def parse_reinstall(data: dict, source: str, mode: RemovalMode, snap: bool, flatpak: bool) -> Plan:
    """A Reinstall names one item and the History record of its removal, and nothing else: the
    helper reads what it needs from that record and from the Source."""
    history, restore = data.get("history"), data.get("restore_snapshot", False)
    if source not in ("apt", "snap", "flatpak"):
        raise PlanRejected("AppImages and Manual Installs can't be reinstalled.")
    if (data["mode"] != "remove" or data["mark_explicit"] != [] or data["old_revisions"] != []
            or data["steps"] != [] or {"user_data", "cleanup_files", "left_behind"} & set(data)):
        raise PlanRejected("A reinstall names one item and nothing else.")
    if not (isinstance(history, str) and HISTORY_ID_RE.fullmatch(history)):
        raise PlanRejected("A reinstall must name the History record of the removal it undoes.")
    if type(restore) is not bool or (restore and not snap):
        raise PlanRejected("Only a snap reinstall can restore a backup snapshot.")
    items = _refs(data["items"]) if flatpak else _names(data["items"], "items", snap=snap)
    if len(items) != 1:
        raise PlanRejected("A reinstall names exactly one item.")
    return Plan("reinstall", source, mode, items, (), _fingerprint(data), per_user=flatpak and data["per_user"],
                history=history, restore_snapshot=restore)
