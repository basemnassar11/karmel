"""Run inside the VM as the unprivileged test user: the plan the window would send for a snap.

    make_snap_plan.py SNAP PLAN_FILE [MODE]

Writes the confirmed plan (one JSON line) for removing SNAP to PLAN_FILE, from a real
Preview of the VM's real snapd (read-only API calls), and prints the Preview's old
revisions of other snaps as "<snap> <revision>" lines. Exits 1 if the Preview refuses.
Changes nothing.
"""

import sys

from karmel.backends.snap import SnapBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.helper.protocol import plan_from_preview
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    name, plan_file = argv[1], argv[2]
    mode = RemovalMode[argv[3].upper()] if len(argv) > 3 else RemovalMode.REMOVE
    backend = SnapBackend()
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=read_machine_facts())
    if preview.refused:
        print(f"the Preview refuses removing {name}", file=sys.stderr)
        return 1
    plan = plan_from_preview(preview)
    with open(plan_file, "wb") as out:
        out.write(plan.to_line())
    for snap, revision in plan.old_revisions:
        print(snap, revision)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
