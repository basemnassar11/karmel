"""Real Removals in a disposable LXD VM (seam 3). Skipped when LXD is unavailable.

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


def _lxd_available() -> bool:
    if shutil.which("lxc") is None:
        return False
    try:
        return subprocess.run(
            ["lxc", "info"], capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


LXD_AVAILABLE = _lxd_available()


@pytest.mark.skipif(not LXD_AVAILABLE, reason="LXD is not available (sudo snap install lxd && sudo lxd init --auto)")
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_scenario_passes_in_a_vm(scenario):
    release = os.environ.get("KARMEL_VM_RELEASE", "24.04")
    run = subprocess.run(
        [str(REPO / "scripts/vm-test.sh"), "--release", release, scenario],
        capture_output=True, text=True, timeout=1800)
    assert run.returncode == 0, run.stdout + run.stderr
