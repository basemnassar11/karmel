#!/bin/bash
# Snap Reinstall from the History, with the backup snapshot restored, through the real pkexec,
# helper and the VM's real snapd. Needs the Snap Store, so the VM needs network access.
# NOT YET RUN: written where lxd is not installed, so check the store, snapshot and restore
# assumptions below the first time it runs in a VM.
#   hello-world (a tiny store snap) is installed with some data in ~karmel-test/snap/hello-world,
#   removed with "Remove" through the helper (snapd keeps a backup snapshot, ADR 0003), then
#   reinstalled from the History with the snapshot ticked.
# Expect: the Preview offers the snapshot; afterwards the snap is installed from the same channel and
# its data file is back; the History has a finished reinstall with an "install" and a "restore_snapshot"
# step; a second Reinstall without a snapshot to restore is possible once the snap is removed again.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

command -v snap >/dev/null || fail "snapd is not installed in this VM"
snap wait system seed.loaded
SNAP=hello-world
DATA=/home/karmel-test/snap/$SNAP/common

snap_installed() { snap list "$1" >/dev/null 2>&1; }
tracking() { snap list "$1" | awk 'NR>1 {print $4}'; }
forget_snapshots() {
    local id saved
    saved=$(snap saved 2>&1 || true)
    for id in $(awk -v s="$SNAP" 'NR>1 && $0 ~ s {print $1}' <<<"$saved"); do snap forget "$id" >/dev/null || true; done
}
trap 'snap remove --purge "$SNAP" >/dev/null 2>&1 || true; forget_snapshots' EXIT
expect_done() {
    [ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
    [ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
}

snap install "$SNAP" >/dev/null
channel=$(tracking "$SNAP")
install -d -o karmel-test -g karmel-test "$DATA"
echo data > "$DATA/file"
chown karmel-test: "$DATA/file"

# Remove it through the helper: "Remove" keeps snapd's backup snapshot.
runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
    python3 /srv/karmel-vm/make_snap_plan.py "$SNAP" "$WORK/plan.json" remove >/dev/null
run_helper
expect_done
snap_installed "$SNAP" && fail "$SNAP should be gone"
[ ! -e "$DATA/file" ] || fail "snapd should have deleted the snap's data (ADR 0003)"

# The Preview offers the snapshot; ticking it restores the data after the install.
preview=$(make_reinstall_plan snap "$SNAP" --restore)
grep -qx snapshot <<<"$preview" || fail "the Preview did not offer the backup snapshot: $preview"
run_helper reinstall
expect_done
snap_installed "$SNAP" || fail "$SNAP should be installed again"
[ "$(tracking "$SNAP")" = "$channel" ] || fail "$SNAP should track $channel again, it tracks $(tracking "$SNAP")"
[ "$(cat "$DATA/file")" = data ] || fail "the snapshot's data was not restored"

python3 - <<'PY' || fail "the History does not show a finished reinstall with its two steps"
import json
records = [json.loads(l) for l in open("/var/lib/karmel/history.jsonl") if l.strip()]
op = [r for r in records if r["kind"] == "reinstall"]
done = [r for r in op if r["record"] == "operation" and r["status"] == "done"]
steps = [(r["name"], r["outcome"]) for r in op if r["record"] == "step"]
assert done and steps == [("install", "done"), ("restore_snapshot", "done")], (steps, op)
PY

# "Remove completely" keeps no snapshot, so the next Preview has none to offer.
runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
    python3 /srv/karmel-vm/make_snap_plan.py "$SNAP" "$WORK/plan.json" remove_completely >/dev/null
forget_snapshots
run_helper
expect_done
preview=$(make_reinstall_plan snap "$SNAP")
grep -qx snapshot <<<"$preview" && fail "a snap removed completely should have no snapshot to restore: $preview"
run_helper reinstall
expect_done
snap_installed "$SNAP" || fail "$SNAP should be installed again"

echo "reinstall_snap: ok"
