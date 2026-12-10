"""Run the helper on a snap Removal against a fake snapd (seam 2). Never touches the real snapd:
the helper in test mode only talks to the socket named by KARMEL_HELPER_TEST_SNAPD."""

from __future__ import annotations

from karmel.backends.snap import SnapBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.helper.protocol import Plan, plan_from_preview
from tests.support.helper_run import HelperResult, plan_json, run_helper


def snap_plan(snapd, name, mode=RemovalMode.REMOVE, unticked=()) -> Plan:
    """The plan the window would send for this snap: made from a real Preview of the fake."""
    backend = SnapBackend(snapd.start().socket)
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=MachineFacts())
    return plan_from_preview(preview, ticked_steps=[st.kind for st in preview.cleanup_steps if st.kind not in unticked])


def run_snap_helper(root, snapd, plan: Plan | dict, **kw) -> HelperResult:
    env = {"KARMEL_HELPER_TEST_SNAPD": str(snapd.socket)}
    return run_helper(root, "remove", stdin=plan_json(plan), env=env, **kw)
