#!/bin/bash
# Real Removals are tested only in a disposable LXD virtual machine, never on this machine.
# This is the one command for that: it creates a VM, installs Karmel's helper and polkit
# policy in it, runs the scenarios in tests/vm/scenarios/ (add a file there to add one),
# and destroys the VM.
#
#   scripts/vm-test.sh [--release 24.04|26.04] [--keep] [--dry-run] [SCENARIO...]
#
#   --release  Ubuntu release of the VM (default 24.04)
#   --keep     leave the VM running afterwards (it is named in the output; delete it yourself)
#   --dry-run  print the lxc commands that would run, and run nothing (needs no lxc)
#   SCENARIO   a file name in tests/vm/scenarios/ without .sh; default: all of them
#
# Needs the lxd snap:  sudo snap install lxd && sudo lxd init --auto
# and your user in the lxd group. Exit codes: 0 all passed, 1 a scenario failed, 2 cannot run.
set -euo pipefail

die() { echo "vm-test: $*" >&2; exit 2; }

# Before the lxc check only bash builtins run, so --dry-run and the usage errors work anywhere.
[[ ${BASH_SOURCE[0]} == */* ]] || die "run this script by its path, e.g. scripts/vm-test.sh"
REPO=$(cd "${BASH_SOURCE[0]%/*}/.." && pwd)
RELEASE=24.04 KEEP=0 DRY=0 SCENARIOS=()

while (($#)); do
    case $1 in
        --release) (($# > 1)) || die "--release needs a value"; RELEASE=$2; shift 2 ;;
        --keep) KEEP=1; shift ;;
        --dry-run) DRY=1; shift ;;
        -h | --help) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d'; exit 0 ;;
        -*) die "unknown option $1" ;;
        *) SCENARIOS+=("$1"); shift ;;
    esac
done

[[ $RELEASE == 24.04 || $RELEASE == 26.04 ]] || die "--release must be 24.04 or 26.04 (ADR 0002), not $RELEASE"

if ((${#SCENARIOS[@]} == 0)); then
    for file in "$REPO"/tests/vm/scenarios/*.sh; do
        [[ -e $file ]] || continue
        file=${file##*/}
        SCENARIOS+=("${file%.sh}")
    done
fi
((${#SCENARIOS[@]})) || die "no scenarios in tests/vm/scenarios/"
for s in "${SCENARIOS[@]}"; do
    [[ $s =~ ^[A-Za-z0-9_-]+$ && -f $REPO/tests/vm/scenarios/$s.sh ]] || die "no scenario named '$s' in tests/vm/scenarios/"
done

if ((!DRY)); then
    command -v lxc >/dev/null || die "lxc is not installed. Real Removals are tested only in LXD VMs, so install LXD first:
    sudo snap install lxd && sudo lxd init --auto
and make sure your user is in the lxd group (sudo usermod -aG lxd \$USER, then log in again).
To see what this script would do without LXD, run it with --dry-run."
    lxc info >/dev/null 2>&1 || die "lxc is installed but cannot reach LXD. Run 'sudo lxd init --auto' and make sure your user is in the lxd group."
fi

# run: print the command in a dry run, run it otherwise.
run() {
    if ((DRY)); then
        printf '+'
        printf ' %q' "$@"
        echo
    else
        "$@"
    fi
}

NAME=karmel-vm-test-$$-$RANDOM
IN_VM=/root/karmel

destroy_vm() {
    if ((KEEP)); then
        echo "vm-test: kept VM $NAME (shell: lxc exec $NAME -- bash; remove: lxc delete --force $NAME)"
    else
        run lxc delete --force "$NAME" || echo "vm-test: could not delete $NAME; remove it with: lxc delete --force $NAME" >&2
    fi
}
trap destroy_vm EXIT

# --vm: a real virtual machine, not a container, because the helper runs dpkg and systemd for real.
run lxc launch "ubuntu:$RELEASE" "$NAME" --vm

if ((DRY)); then
    echo "+ (wait until the VM's agent answers, then: lxc exec $NAME -- cloud-init status --wait)"
else
    for _ in {1..150}; do
        lxc exec "$NAME" -- true >/dev/null 2>&1 && break
        sleep 2
    done
    lxc exec "$NAME" -- cloud-init status --wait >/dev/null || true # exits non-zero on harmless warnings
fi

run lxc exec "$NAME" -- mkdir -p "$IN_VM"
if ((DRY)); then
    echo "+ tar -C $REPO -cf - karmel data debian pyproject.toml scripts tests/vm | lxc exec $NAME -- tar -C $IN_VM -xf -"
else
    tar -C "$REPO" --exclude=__pycache__ -cf - karmel data debian pyproject.toml scripts tests/vm | lxc exec "$NAME" -- tar -C "$IN_VM" -xf -
fi
run lxc exec "$NAME" -- bash "$IN_VM/tests/vm/provision.sh"

failed=()
for s in "${SCENARIOS[@]}"; do
    echo "== $s ($RELEASE)"
    if run lxc exec "$NAME" -- bash "$IN_VM/tests/vm/scenarios/$s.sh"; then
        ((DRY)) || echo "PASS $s"
    else
        echo "FAIL $s"
        failed+=("$s")
    fi
done

if ((${#failed[@]})); then
    echo "vm-test: ${#failed[@]} of ${#SCENARIOS[@]} scenarios failed: ${failed[*]}"
    exit 1
fi
if ((DRY)); then
    echo "vm-test: dry run, nothing was run"
else
    echo "vm-test: all ${#SCENARIOS[@]} scenarios passed on Ubuntu $RELEASE"
fi
