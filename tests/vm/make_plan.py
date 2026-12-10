"""Run inside the VM as the unprivileged test user: the plan the window would send.

    make_plan.py PACKAGE PLAN_FILE [MODE [STEP ...]]

Writes the confirmed plan (one JSON line) for removing PACKAGE to PLAN_FILE, from a
real Preview of the VM's real APT system, and prints the Preview's Orphaned
Dependencies, one per line, so a scenario can check what the user would have seen.
Each STEP (a Cleanup Step as the helper names it: unused_packages, leftover_config,
package_cache) is ticked in the plan. Exits 1 if the Preview refuses the Removal or
has nothing to clean for a ticked step. Changes nothing.
"""

import sys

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
    preview = plan_removal(backend, item, mode, machine=read_machine_facts())
    if preview.refused:
        print(f"the Preview refuses removing {name}", file=sys.stderr)
        return 1
    ticked = [CleanupKind[n.upper()] for n in argv[4:]]
    offered = {s.kind for s in preview.cleanup_steps if s.entries}
    if missing := [k.name for k in ticked if k not in offered]:
        print(f"the Preview has nothing to clean for {', '.join(missing)}", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_preview(preview, ticked).to_line())
    for dep in preview.orphaned_dependencies:
        print(dep.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
