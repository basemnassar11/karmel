"""The VM harness (scripts/vm-test.sh), checked without a VM.

lxc is not needed here: the harness must fail clearly without it, and its dry run
must print the lxc commands it would run, so the plumbing is reviewable anywhere.
"""

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HARNESS = REPO / "scripts" / "vm-test.sh"


def harness(*args, tmp_path):
    """Run the harness with an empty PATH, so no real lxc can be reached."""
    return subprocess.run(
        ["/bin/bash", str(HARNESS), *args], cwd=tmp_path, env={"PATH": str(tmp_path)},
        capture_output=True, text=True, timeout=30)


def test_without_lxc_it_fails_and_says_what_to_install(tmp_path):
    run = harness(tmp_path=tmp_path)
    assert run.returncode == 2
    assert "lxc" in run.stderr and "sudo snap install lxd" in run.stderr


def test_dry_run_needs_no_lxc_and_prints_the_whole_lifecycle(tmp_path):
    run = harness("--dry-run", tmp_path=tmp_path)
    assert run.returncode == 0, run.stderr
    lines = [line for line in run.stdout.splitlines() if line.startswith("+ ")]
    launch = next(i for i, line in enumerate(lines) if " launch ubuntu:24.04 " in line and "--vm" in line)
    provision = next(i for i, line in enumerate(lines) if "provision.sh" in line)
    scenario = next(i for i, line in enumerate(lines) if "scenarios/apt_removal_orphan.sh" in line)
    delete = next(i for i, line in enumerate(lines) if " delete --force " in line)
    assert launch < provision < scenario < delete


def test_dry_run_takes_the_release_and_keeps_the_vm_on_request(tmp_path):
    run = harness("--dry-run", "--release", "26.04", "--keep", tmp_path=tmp_path)
    assert " launch ubuntu:26.04 " in run.stdout
    assert not any(line.startswith("+ ") and " delete " in line for line in run.stdout.splitlines())
    assert "kept VM" in run.stdout


def test_an_unknown_scenario_is_refused(tmp_path):
    run = harness("--dry-run", "no_such_scenario", tmp_path=tmp_path)
    assert run.returncode == 2
    assert "no_such_scenario" in run.stderr


def test_unknown_release_is_refused(tmp_path):
    run = harness("--dry-run", "--release", "22.04", tmp_path=tmp_path)
    assert run.returncode == 2
    assert "24.04" in run.stderr and "26.04" in run.stderr


def test_every_vm_script_is_valid_bash():
    vm = REPO / "tests/vm"
    scripts = [HARNESS, *sorted(vm.glob("*.sh")), *sorted((vm / "scenarios").glob("*.sh"))]
    assert len(scripts) >= 4
    for script in scripts:
        done = subprocess.run(["/bin/bash", "-n", str(script)], capture_output=True, text=True)
        assert done.returncode == 0, f"{script}: {done.stderr}"
