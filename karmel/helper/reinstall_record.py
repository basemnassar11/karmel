"""What a Reinstall reads before it changes anything: the History record of the removal it undoes
(and the facts in it, kept only if well formed), and whether the Source still offers the item."""

from __future__ import annotations

import re
from pathlib import Path

from karmel.core.reinstall import blocked_reason, entry_for_item, refusal
from karmel.helper.plan import Plan
from karmel.helper.plan_fields import PlanRejected
from karmel.history import HistoryEntry, history_path, read_history

# What the History may tell us to pass on to snapd and libflatpak: checked, since it ends up in a URL or an argument.
_CHANNEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*(/[A-Za-z0-9][A-Za-z0-9._\-]*){0,2}")
_REMOTE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
_CONFINEMENTS = ("strict", "classic", "devmode")


def removal_record(plan: Plan, test_root: Path | None) -> HistoryEntry:
    """The finished removal the plan names, which must be of exactly this item from this Source."""
    entry = next((e for e in read_history(history_path(test_root)) if e.id == plan.history), None)
    if entry is None:
        raise PlanRejected("The History has no such removal, so there is nothing to reinstall.")
    item_name = plan.items[0]
    scoped = entry_for_item(entry, item_name) if entry.source == "multi" else entry
    if scoped.source != plan.source or scoped.items != plan.items:
        raise PlanRejected("The History has no such removal, so there is nothing to reinstall.")
    if reason := blocked_reason(entry, item_name if entry.source == "multi" else None):
        raise PlanRejected(reason)
    if plan.source == "flatpak" and bool(scoped.details.get("per_user")) != plan.per_user:
        raise PlanRejected("The plan names a different Flatpak installation from the one it was removed from.")
    return scoped


def reinstall_details(entry: HistoryEntry) -> dict:
    """The History's facts, kept only if they are well formed (anything else is dropped)."""
    raw = entry.details
    details: dict = {k: raw[k] for k in ("version", "build") if isinstance(raw.get(k), str)}
    if isinstance(raw.get("channel"), str) and (not raw["channel"] or _CHANNEL_RE.fullmatch(raw["channel"])):
        details["channel"] = raw["channel"]
    if raw.get("confinement") in _CONFINEMENTS:
        details["confinement"] = raw["confinement"]
    if raw.get("devmode") is True:
        details["devmode"] = True
    if entry.source == "flatpak":
        if not (isinstance(raw.get("origin"), str) and _REMOTE_RE.fullmatch(raw["origin"])):
            raise PlanRejected("The History does not say which remote this Flatpak came from.")
        details |= {"origin": raw["origin"], "per_user": bool(raw.get("per_user"))}
    return details


def check_offer(entry: HistoryEntry, offer) -> None:
    """Not installed now, still offered, installable: or the plan is refused, nothing changed."""
    if reason := refusal(entry, offer):
        raise PlanRejected(reason)
