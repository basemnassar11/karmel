"""Run inside the VM as the unprivileged test user: the plan the window would send for a Repair.

    make_repair_plan.py PLAN_FILE

Writes the confirmed plan (one JSON line) from a real Repair Preview of the VM's real APT
system, and prints what the Preview showed, one per line: "finish NAME" (an interrupted
package), "install NAME" and "remove NAME" (what fixing dependencies would change). Exits 1
if the Preview refuses the Repair or there is nothing to repair. Changes nothing.
"""

import sys

from karmel.backends.apt_repair import simulate_repair
from karmel.core.repair import plan_repair
from karmel.helper.protocol import plan_from_repair
from karmel.machine_facts import read_machine_facts


def main(argv: list[str]) -> int:
    preview = plan_repair(simulate_repair("/"), read_machine_facts())
    sim = preview.simulation
    if preview.refused or not sim.needed:
        print("the Preview refuses the Repair or finds nothing to repair", file=sys.stderr)
        return 1
    with open(argv[1], "wb") as out:
        out.write(plan_from_repair(preview).to_line())
    for name in sim.interrupted:
        print(f"finish {name}")
    for name, _version in sim.installs:
        print(f"install {name}")
    for item in sim.removals:
        print(f"remove {item.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
