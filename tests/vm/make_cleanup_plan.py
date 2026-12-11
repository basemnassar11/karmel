"""Run inside the VM as the unprivileged test user: the plan the window would send for "Clean up system".

    make_cleanup_plan.py PLAN_FILE [STEP ...]

Writes the confirmed plan (one JSON line) to PLAN_FILE, from a real Preview over the VM's real APT,
snapd and libflatpak (every installation) and its Left-behind Entries, built the way the window builds
it. STEPs name the steps to tick as the helper does (unused_packages, leftover_config, package_cache,
old_snap_revisions, unused_runtimes, left_behind); with none, every step is ticked. Prints what the Preview
offered, one "<step> <entry>" line each, so a scenario can check what the user would have seen.
Changes nothing.
"""

import sys
from pathlib import Path

from karmel.backends.apt import AptBackend
from karmel.backends.flatpak import FlatpakBackend
from karmel.backends.snap import SnapBackend
from karmel.core.model import CleanupKind
from karmel.core.system_cleanup import plan_cleanup
from karmel.helper.protocol import plan_from_cleanup
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    plan_file, wanted = argv[1], argv[2:]
    apt, snap, flatpak = (b if b.is_available() else None for b in (AptBackend("/"), SnapBackend(), FlatpakBackend()))
    preview = plan_cleanup(apt, snap, flatpak, machine=read_machine_facts(),
                           system_root=Path("/"), home=Path.home())
    ticked = [k for k in CleanupKind if k.name.lower() in wanted] if wanted else None
    with open(plan_file, "wb") as out:
        out.write(plan_from_cleanup(preview, ticked).to_line())
    for step in preview.steps:
        for entry in step.entries:
            print(step.kind.name.lower(), entry.name, entry.revision, sep=" ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
