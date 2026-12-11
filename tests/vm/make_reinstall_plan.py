"""Run inside the VM as the unprivileged test user: the plan the window would send for a Reinstall.

    make_reinstall_plan.py apt|snap|flatpak ITEM PLAN_FILE [--restore]

ITEM is what was removed: a package name, a snap name, or a Flatpak application id. Finds the
newest finished removal of it in the History (/var/lib/karmel/history.jsonl, readable by everyone),
reads what the Source offers now (read-only: apt's cache, snapd's find and snapshots, libflatpak's
remote listing) and writes the confirmed plan (one JSON line) to PLAN_FILE. With --restore the
snap's backup snapshot is ticked. Prints the Preview, one line each: "install ...", "dependency
NAME", "note TEXT", "snapshot". Exits 1, printing why, if the Preview refuses. Changes nothing.
"""

import sys

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.reinstall import display_name, entry_for_item, plan_reinstall
from karmel.helper.protocol_reinstall import plan_from_reinstall
from karmel.history import HISTORY_PATH, read_history

BACKENDS = {"apt": AptBackend, "snap": SnapBackend, "flatpak": FlatpakBackend}


def main(argv: list[str]) -> int:
    source, item, plan_file = argv[1:4]
    restore = "--restore" in argv[4:]
    candidates = []
    for e in read_history(HISTORY_PATH):
        if e.kind != "remove" or e.status != "done":
            continue
        if e.source == source and display_name(e) == item:
            candidates.append(e)
        elif e.source == "multi":
            for raw in e.items:
                scoped = entry_for_item(e, raw)
                if scoped.source == source and display_name(scoped) == item:
                    candidates.append(scoped)
    if not candidates:
        print(f"the History has no finished removal of {item}", file=sys.stderr)
        return 1
    preview = plan_reinstall(candidates[-1], BACKENDS[source]())
    if preview.refused:
        print(f"the Preview refuses: {preview.refused}", file=sys.stderr)
        return 1
    if restore and not preview.snapshot_offered:
        print("the Preview does not offer a backup snapshot", file=sys.stderr)
        return 1
    with open(plan_file, "wb") as out:
        out.write(plan_from_reinstall(preview, restore).to_line())
    print("install", preview.name, preview.offer.version, preview.offer.where)
    for name in preview.offer.dependencies:
        print("dependency", name)
    for note in preview.warnings:
        print("note", note)
    if preview.snapshot_offered:
        print("snapshot")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
