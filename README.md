# Karmel

A desktop app that lists all software installed on an Ubuntu machine, rates how trustworthy each item is, and removes items safely together with what they leave behind. See `GLOSSARY.md` for the vocabulary and `AGENTS.md` for the layout and how to run the unit tests (`python3 -m pytest`).

## Running the VM tests

Real Removals are tested only in disposable LXD virtual machines, never on your own machine. The unit tests never change the system; the VM scenarios make real `apt` removals through the real `pkexec` and helper, inside a throwaway VM.

**Prerequisite: the `lxd` snap.** Install and initialise it once:

```
sudo snap install lxd
sudo lxd init --auto
sudo usermod -aG lxd "$USER"   # then log out and in again
```

The machine needs hardware virtualisation (KVM), because the scenarios use `lxc launch --vm`, not containers. The VM downloads an Ubuntu cloud image and installs a few packages, so it needs network access.

**Run them with one command:**

```
scripts/vm-test.sh                       # every scenario, on Ubuntu 24.04
scripts/vm-test.sh --release 26.04       # on Ubuntu 26.04
scripts/vm-test.sh apt_removal_orphan    # one scenario
scripts/vm-test.sh --keep                # leave the VM for inspection (delete it yourself)
scripts/vm-test.sh --dry-run             # print the lxc commands, run nothing (works without LXD)
```

The script creates the VM, installs Karmel's helper and polkit policy in it (as `scripts/dev-install-helper.sh` does), runs each scenario, prints `PASS` or `FAIL` for each and destroys the VM. Without `lxc` it stops and says what to install.

`python3 -m pytest` runs the same scenarios as `tests/vm/test_scenarios.py` (one VM per scenario; set `KARMEL_VM_RELEASE=26.04` to change the release). They are skipped when `lxc` is not installed.

**Adding a scenario:** add a bash script to `tests/vm/scenarios/` that `source`s `../lib.sh` and checks the system state afterwards (`assert_installed`, `assert_absent`, `fail`). It runs inside the VM as root; see `apt_removal_orphan.sh`. Scenarios share the VM, so use package names of your own and clean up after yourself.
