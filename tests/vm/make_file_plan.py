"""Run inside the VM as the unprivileged test user: the plan the window would send for an
AppImage or Manual Install Removal.

    make_file_plan.py SOURCE NAME PLAN_FILE [MODE]

SOURCE is appimage or manual. Writes the confirmed plan (one JSON line) for removing NAME to
PLAN_FILE, from a real Preview of the VM's real filesystem and the test user's home, and prints
what the Preview showed: one line per file, "trash PATH" or "delete PATH", then
"freed N" and "trashed N" for the two sizes. Exits 1 if the Preview refuses the Removal.
Changes nothing.
"""

import sys
from pathlib import Path

from karmel.backends.appimage import AppImageBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.core.model import RemovalMode
from karmel.core.planning import plan_removal
from karmel.helper.protocol import plan_from_preview
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    source, name, plan_file = argv[1:4]
    mode = RemovalMode[argv[4].upper()] if len(argv) > 4 else RemovalMode.REMOVE
    backend = AppImageBackend(Path.home()) if source == "appimage" else ManualInstallBackend("/", Path.home())
    item = next(i for i in backend.list_items() if i.name == name)
    preview = plan_removal(backend, item, mode, machine=read_machine_facts(),
                           inventory=backend.list_items(), home=Path.home())
    if preview.refused:
        print(f"the Preview refuses removing {name}: {preview.cannot_remove}", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_preview(preview).to_line())
    for f in (*preview.files, *preview.cleanup_files):
        print(("trash " if f.to_trash else "delete ") + str(f.path))
    print(f"freed {preview.space_freed}")
    print(f"trashed {preview.trashed_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
