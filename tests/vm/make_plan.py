"""Run inside the VM as the unprivileged test user: the plan the window would send.

    make_plan.py PACKAGE PLAN_FILE [MODE [USER_DATA_FOLDER...]]

Writes the confirmed plan (one JSON line) for removing PACKAGE to PLAN_FILE, from a
real Preview of the VM's real APT system, and prints the Preview's Orphaned
Dependencies, one per line, so a scenario can check what the user would have seen.
Each USER_DATA_FOLDER is a Leftover User Data folder the user ticked; it must be one the
Preview offered from the invoking user's home. Exits 1 if the Preview refuses the Removal
or does not offer a ticked folder. Changes nothing.
"""

import sys
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.helper.protocol import plan_from_preview
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    name, plan_file = argv[1], argv[2]
    mode = RemovalMode[argv[3].upper()] if len(argv) > 3 else RemovalMode.REMOVE
    backend = AptBackend("/")
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=read_machine_facts(),
                           inventory=backend.list_items(), home=Path.home())
    if preview.refused:
        print(f"the Preview refuses removing {name}", file=sys.stderr)
        return 1
    ticked = [Path(p) for p in argv[4:]]
    offered = {e.path for e in preview.leftover_user_data}
    if missing := [str(p) for p in ticked if p not in offered]:
        print(f"the Preview does not offer: {', '.join(missing)}", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_preview(preview, ticked).to_line())
    for dep in preview.orphaned_dependencies:
        print(dep.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
