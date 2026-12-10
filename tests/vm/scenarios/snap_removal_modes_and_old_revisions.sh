#!/bin/bash
# Snap Removal in both modes, and the old-revisions Cleanup Step, through the real pkexec
# and helper against the VM's real snapd. NOT YET RUN: written where lxd is not installed,
# so check the snapshot and revision assumptions below the first time it runs in a VM.
#   karmel-vm-keep   two local revisions, x1 (disabled) and x2 (active): the step's target
#   karmel-vm-plain  removed with "Remove": snapd keeps a backup snapshot of its data
#   karmel-vm-purge  removed with "Remove completely": no snapshot
# Expect: both snaps are gone; the plain one has a saved snapshot and the purged one has
# none; x1 of karmel-vm-keep is gone and x2 (the current revision) is still active.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

command -v snap >/dev/null || fail "snapd is not installed in this VM"
snap wait system seed.loaded
command -v mksquashfs >/dev/null || apt-get install -y -qq squashfs-tools >/dev/null

# build_snap NAME VERSION: a tiny local snap with no apps in $WORK/NAME.snap.
build_snap() {
    local dir="$WORK/snap-$1"
    rm -rf "$dir"; mkdir -p "$dir/meta"
    printf 'name: %s\nversion: "%s"\nsummary: Karmel VM test snap\ndescription: Karmel VM test snap\nbase: core22\nconfinement: strict\n' \
        "$1" "$2" > "$dir/meta/snap.yaml"
    mksquashfs "$dir" "$WORK/$1.snap" -noappend -quiet >/dev/null
}
snap_installed() { snap list "$1" >/dev/null 2>&1; }
# revisions NAME: every installed revision as "<rev> active|disabled".
revisions() { snap list --all "$1" 2>/dev/null | awk 'NR>1 { print $3, ($NF ~ /disabled/ ? "disabled" : "active") }'; }
# has_snapshot NAME: whether snapd holds a backup snapshot of NAME (captured first: no SIGPIPE under pipefail).
has_snapshot() { local saved; saved=$(snap saved 2>&1 || true); grep -q "$1" <<<"$saved"; }
# give_data NAME: user data under ~karmel-test/snap/NAME, so snapd has something to back up.
give_data() {
    install -d -o karmel-test -g karmel-test "/home/karmel-test/snap/$1/common"
    echo data > "/home/karmel-test/snap/$1/common/file"
    chown karmel-test: "/home/karmel-test/snap/$1/common/file"
}
# make_plan_snap NAME MODE: confirm the Preview of removing the snap as the test user.
# Writes $WORK/plan.json; prints the old revisions the Preview offered, "<snap> <revision>".
make_plan_snap() {
    runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_snap_plan.py "$1" "$WORK/plan.json" "$2"
}
expect_done() {
    [ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
    [ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
}

build_snap karmel-vm-keep 1
snap install --dangerous "$WORK/karmel-vm-keep.snap" >/dev/null
build_snap karmel-vm-keep 2
snap install --dangerous "$WORK/karmel-vm-keep.snap" >/dev/null   # x1 is now disabled
build_snap karmel-vm-plain 1; snap install --dangerous "$WORK/karmel-vm-plain.snap" >/dev/null
build_snap karmel-vm-purge 1; snap install --dangerous "$WORK/karmel-vm-purge.snap" >/dev/null
give_data karmel-vm-plain
give_data karmel-vm-purge
[ "$(revisions karmel-vm-keep | grep -c disabled)" = 1 ] || fail "karmel-vm-keep should have one disabled revision: $(revisions karmel-vm-keep)"

# "Remove": the old-revisions step is ticked, so the disabled revision goes too.
offered=$(make_plan_snap karmel-vm-plain remove)
grep -qx "karmel-vm-keep x1" <<<"$offered" || fail "the Preview did not offer karmel-vm-keep x1: $offered"
grep -qx "karmel-vm-keep x2" <<<"$offered" && fail "the Preview offered the current revision x2"
run_helper
expect_done
snap_installed karmel-vm-plain && fail "karmel-vm-plain should be gone"
has_snapshot karmel-vm-plain || fail "Remove should keep a backup snapshot of karmel-vm-plain"
[ "$(revisions karmel-vm-keep)" = "x2 active" ] || fail "only the current revision of karmel-vm-keep should remain: $(revisions karmel-vm-keep)"

# "Remove completely": purge, so snapd keeps no snapshot.
make_plan_snap karmel-vm-purge remove_completely >/dev/null
run_helper
expect_done
snap_installed karmel-vm-purge && fail "karmel-vm-purge should be gone"
has_snapshot karmel-vm-purge && fail "Remove completely should keep no snapshot of karmel-vm-purge"

snap remove --purge karmel-vm-keep >/dev/null
echo "snap_removal_modes_and_old_revisions: ok"
