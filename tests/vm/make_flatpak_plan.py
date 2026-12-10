"""Run inside the VM as the unprivileged test user: the plan the window would send for a Flatpak.

    make_flatpak_plan.py [--force] NAME system|user PLAN_FILE [USER_DATA_FOLDER...]

Writes the confirmed plan (one JSON line) for removing the Flatpak NAME from the system or the
user installation, from a real Preview over the VM's real libflatpak, and prints the runtimes the
Preview offered to remove with it, one per line. Each USER_DATA_FOLDER is a Leftover User Data
folder the user ticked. Exits 1 if the Preview refuses the Removal, unless --force: that writes
the plan anyway, so a scenario can check that the helper refuses it on its own. Changes nothing.
"""

import sys
from pathlib import Path

from karmel.backends.flatpak import FlatpakBackend
from karmel.core.model import CleanupKind, RemovalMode
from karmel.core.planning import plan_removal
from karmel.helper.protocol import plan_from_preview
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    force = argv[1] == "--force"
    name, where, plan_file, *folders = argv[2 if force else 1:]
    backend = FlatpakBackend()
    items = backend.list_items()
    item = next(i for i in items if i.name == name and i.flatpak.per_user == (where == "user"))
    preview = plan_removal(backend, item, RemovalMode.REMOVE, machine=read_machine_facts(),
                           inventory=items, home=Path.home())
    if preview.refused and not force:
        print(f"the Preview refuses removing {name}", file=sys.stderr)
        return 1
    ticked = [Path(p) for p in folders]
    offered = {e.path for e in preview.leftover_user_data}
    if missing := [str(p) for p in ticked if p not in offered]:
        print(f"the Preview does not offer: {', '.join(missing)}", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_preview(preview, ticked).to_line())
    for step in preview.cleanup_steps:
        if step.kind is CleanupKind.UNUSED_RUNTIMES:
            for entry in step.entries:
                print(entry.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
