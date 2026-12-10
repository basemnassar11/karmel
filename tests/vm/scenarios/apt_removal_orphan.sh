#!/bin/bash
# APT Removal with an Orphaned Dependency, through the real pkexec and helper.
#   karmel-vm-app  depends on  karmel-vm-lib  (installed only for the app: automatic)
#   karmel-vm-old  was already unneeded before this Operation (an Unused Package)
# Expect: the Preview lists karmel-vm-lib as Orphaned; after the Removal the app and
# the lib are gone and the Unused Package is still installed (only its own Cleanup
# Step may remove it).
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

build_deb karmel-vm-lib
build_deb karmel-vm-app karmel-vm-lib
build_deb karmel-vm-old
apt-get install -y -qq "$WORK/karmel-vm-lib.deb" "$WORK/karmel-vm-app.deb" "$WORK/karmel-vm-old.deb"
apt-mark auto karmel-vm-lib karmel-vm-old >/dev/null
assert_installed karmel-vm-app

orphans=$(make_plan karmel-vm-app)
[ "$orphans" = karmel-vm-lib ] || fail "the Preview listed '$orphans' as Orphaned, expected only karmel-vm-lib"

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"

assert_absent karmel-vm-app
assert_absent karmel-vm-lib
assert_installed karmel-vm-old
[ ! -e /usr/share/karmel-vm-app/file ] || fail "the app's files are still on disk"
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"

apt-get purge -y -qq karmel-vm-old >/dev/null
echo "apt_removal_orphan: ok"
