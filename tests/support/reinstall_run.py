"""Run a Reinstall through the helper's process boundary (seam 2), after a real Removal wrote the History.

Never starts pkexec and never runs as root: the helper runs in test mode against fixture state.
"""

from __future__ import annotations

from karmel.core.reinstall import plan_reinstall
from karmel.helper.protocol import Plan
from karmel.helper.protocol_reinstall import plan_from_reinstall
from karmel.history import HistoryEntry, history_path, read_history
from tests.support.helper_run import HelperResult, plan_json, run_helper


def last_removal(root, item: str | None = None) -> HistoryEntry:
    """The newest finished removal in the History (of `item`, if given)."""
    done = [e for e in read_history(history_path(root))
            if e.kind == "remove" and e.status == "done" and (item is None or item in e.items)]
    return done[-1]


def reinstall_plan(entry: HistoryEntry, backend, restore_snapshot: bool = False) -> Plan:
    """The plan the window would send: made from a real Preview of the Source's own offer."""
    preview = plan_reinstall(entry, backend)
    assert not preview.refused, preview.refused
    return plan_from_reinstall(preview, restore_snapshot)


def run_reinstall(root, plan: Plan | dict, **kw) -> HelperResult:
    return run_helper(root, "reinstall", stdin=plan_json(plan), **kw)


def steps_of(root, kind: str = "reinstall") -> list[tuple[str, str]]:
    """(name, outcome) of each step of the newest History entry of this kind."""
    entry = [e for e in read_history(history_path(root)) if e.kind == kind][-1]
    return [(s.name, s.outcome) for s in entry.steps]
