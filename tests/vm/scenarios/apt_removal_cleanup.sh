#!/bin/bash
# APT Removal plus all three APT Cleanup Steps, under one approval, through the real pkexec.
#   karmel-vm-capp  depends on  karmel-vm-clib  (automatic: an Orphaned Dependency)
#   karmel-vm-cold  was already unneeded before this Operation (an Unused Package)
#   karmel-vm-crc   was removed earlier but not purged (leftover configuration)
#   a downloaded .deb sits in the package cache
# Expect: the Removal and every step report done, and afterwards the app, its library
# and the Unused Package are gone, the leftover configuration is purged, the cache is
# empty, and the app itself (removed under "Remove") keeps its configuration: the
# leftover-configuration step never takes what this Operation removed.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

build_deb karmel-vm-clib
build_deb karmel-vm-capp karmel-vm-clib
build_deb karmel-vm-cold
build_deb karmel-vm-crc
apt-get install -y -qq "$WORK/karmel-vm-clib.deb" "$WORK/karmel-vm-capp.deb" \
    "$WORK/karmel-vm-cold.deb" "$WORK/karmel-vm-crc.deb"
apt-mark auto karmel-vm-clib karmel-vm-cold >/dev/null
apt-get remove -y -qq karmel-vm-crc >/dev/null  # removed, configuration kept
cp "$WORK/karmel-vm-cold.deb" /var/cache/apt/archives/
[ "$(dpkg-query -W -f='${db:Status-Status}' karmel-vm-crc)" = config-files ] || fail "karmel-vm-crc is not in the rc state"

orphans=$(make_plan karmel-vm-capp remove unused_packages leftover_config package_cache)
[ "$orphans" = karmel-vm-clib ] || fail "the Preview listed '$orphans' as Orphaned, expected only karmel-vm-clib"

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
[ "$(step_outcomes)" = "unused_packages:done leftover_config:done package_cache:done" ] ||
    fail "unexpected steps: $(step_outcomes)"

assert_absent karmel-vm-capp
assert_absent karmel-vm-clib
assert_absent karmel-vm-cold
[ "$(dpkg-query -W -f='${db:Status-Status}' karmel-vm-capp)" = config-files ] ||
    fail "the removed app should keep its configuration under Remove"
[ "$(dpkg-query -W -f='${db:Status-Status}' karmel-vm-crc 2>/dev/null || echo not-installed)" = not-installed ] ||
    fail "the leftover configuration of karmel-vm-crc was not purged"
[ -z "$(ls /var/cache/apt/archives/*.deb 2>/dev/null)" ] || fail "the package cache was not cleared"
[ -s /var/lib/karmel/history.jsonl ] || fail "the History was not written"
grep -q '"name": "package_cache"' /var/lib/karmel/history.jsonl || fail "the History has no record of the cache step"
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"

apt-get purge -y -qq karmel-vm-capp >/dev/null
echo "apt_removal_cleanup: ok"
