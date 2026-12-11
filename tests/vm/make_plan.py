"""Run inside the VM as the unprivileged test user: the plan the window would send.

    make_plan.py PACKAGE PLAN_FILE [MODE [ARG ...]]

Writes the confirmed plan (one JSON line) for removing PACKAGE to PLAN_FILE, from a
real Preview of the VM's real APT system, and prints the Preview's Orphaned
Dependencies, one per line, so a scenario can check what the user would have seen.
Each ARG ticks something. One starting with / is a Leftover User Data folder, which must be
one the Preview offered from the invoking user's home. Any other is a Cleanup Step as the
helper names it (unused_packages, leftover_config, package_cache, left_behind). Exits 1 if the Preview
refuses the Removal or does not offer what was ticked. Changes nothing.
"""

import sys
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.helper.protocol import plan_from_preview
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    name, plan_file = argv[1], argv[2]
    mode = RemovalMode[argv[3].upper()] if len(argv) > 3 else RemovalMode.REMOVE
    backend = AptBackend("/")
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=read_machine_facts(),
                           inventory=backend.list_items(), home=Path.home(),
                           system_root=Path("/"))
    if preview.refused:
        print(f"the Preview refuses removing {name}", file=sys.stderr)
        return 1
    folders = [Path(a) for a in argv[4:] if a.startswith("/")]
    steps = [CleanupKind[a.upper()] for a in argv[4:] if not a.startswith("/")]
    offered = {e.path for e in preview.leftover_user_data}
    offered_steps = {s.kind for s in preview.cleanup_steps if s.entries}
    if missing := [str(p) for p in folders if p not in offered] + \
            [k.name for k in steps if k not in offered_steps]:
        print(f"the Preview does not offer: {', '.join(missing)}", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_preview(preview, folders, steps).to_line())
    for dep in preview.orphaned_dependencies:
        print(dep.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
