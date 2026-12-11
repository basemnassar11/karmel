"""Real Removals in a disposable LXD VM (seam 3). Skipped when lxc is not installed.

Each scenario is a file in tests/vm/scenarios/; adding a file adds a test. Real
changes are made inside the VM only, never on this machine.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCENARIOS = sorted(p.stem for p in (REPO / "tests/vm/scenarios").glob("*.sh"))


@pytest.mark.skipif(shutil.which("lxc") is None, reason="lxc is not installed (sudo snap install lxd)")
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_scenario_passes_in_a_vm(scenario):
    release = os.environ.get("KARMEL_VM_RELEASE", "24.04")
    run = subprocess.run(
        [str(REPO / "scripts/vm-test.sh"), "--release", release, scenario],
        capture_output=True, text=True, timeout=1800)
    assert run.returncode == 0, run.stdout + run.stderr
