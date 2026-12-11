"""Run the privileged helper as an unprivileged subprocess in test mode (seam 2).

Never starts pkexec and never runs as root: test mode points the helper at a
fixture APT root and makes it change that fixture instead of the machine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.apt_repair import simulate_repair
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.core.repair import plan_repair
from karmel.helper.protocol import Plan, plan_from_preview, plan_from_repair

REPO = Path(__file__).resolve().parents[2]


@dataclass
class HelperResult:
    code: int
    events: list[dict] = field(default_factory=list)
    stderr: str = ""

    @property
    def result(self) -> dict:
        return next(e for e in reversed(self.events) if e.get("event") == "result")


def run_helper(
    root, *argv, stdin: bytes = b"", env=None, on_event=None, kill_when=None,
    test_mode: bool = True,
) -> HelperResult:
    """Run `python -m karmel.helper <argv>`, feed stdin, read JSON lines until it exits.

    stdin stays open until the helper exits, as the window's launcher keeps it open
    for cancel requests. on_event(send, event) may call send(bytes) mid-run; kill_when(event)
    returning True SIGKILLs the helper.
    """
    environ = {"PATH": os.environ["PATH"]}
    if test_mode:
        environ["KARMEL_HELPER_TEST_ROOT"] = str(root)
        environ["KARMEL_HELPER_TEST_FLATPAK_MODULE"] = "tests.support.fake_flatpak"  # the fake libflatpak, from the tests tree
    environ.update(env if env is not None else {})
    proc = subprocess.Popen(
        [sys.executable, "-m", "karmel.helper", *argv], cwd=REPO, env=environ,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def send(data: bytes) -> None:
        try:
            proc.stdin.write(data)
            proc.stdin.flush()
        except BrokenPipeError:  # it refused and exited before reading everything
            pass

    events = []
    send(stdin)
    if b"\n" not in stdin:  # an unfinished line: nothing more will come
        proc.stdin.close()
    for line in proc.stdout:
        event = json.loads(line)
        events.append(event)
        if kill_when and kill_when(event):
            proc.kill()  # SIGKILL: the helper gets no chance to clean up
        if on_event:
            on_event(send, event)
    try:
        proc.stdin.close()
    except (BrokenPipeError, ValueError):
        pass
    code = proc.wait(timeout=30)
    return HelperResult(code, events, proc.stderr.read().decode())


def plan_json(plan: Plan | dict) -> bytes:
    data = plan.to_dict() if isinstance(plan, Plan) else plan
    return json.dumps(data).encode() + b"\n"


APT_STEPS = (CleanupKind.UNUSED_PACKAGES, CleanupKind.LEFTOVER_CONFIG, CleanupKind.PACKAGE_CACHE)


def preview_plan(root, name: str, mode=RemovalMode.REMOVE, keep=frozenset(), user_data=(), steps=(),
                 home=None) -> Plan:
    """The plan the window would send for this Removal: made from a real Preview.
    user_data: the Leftover User Data ticked; steps: the Cleanup Steps ticked (CleanupKinds). None by default.
    home: scan this home folder and `root` for Left-behind Entries, as the window does with / and ~."""
    backend = AptBackend(root)
    item = next(i for i in backend.list_items() if i.name == name)
    scan = {"system_root": root, "home": home, "inventory": backend.list_items()} if home else {}
    preview = plan_removal(backend, item, mode, frozenset(keep), machine=MachineFacts(), **scan)
    return plan_from_preview(preview, user_data, steps)


def repair_plan(root) -> Plan:
    """The plan the window would send for a Repair: made from a real Repair Preview."""
    preview = plan_repair(simulate_repair(root), MachineFacts())
    assert not preview.refused
    return plan_from_repair(preview)


def valid_plan(root, name="app") -> dict:
    return preview_plan(root, name).to_dict()




def file_preview_plan(backend, name, mode=RemovalMode.REMOVE, user_data=(), ticked_steps=None, home=None,
                      system_root=None) -> Plan:
    """The plan the window would send for an AppImage or Manual Install Removal."""
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=MachineFacts(), inventory=[item], home=home,
                           system_root=system_root)
    return plan_from_preview(preview, user_data, ticked_steps)
