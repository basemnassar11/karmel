#!/bin/bash
# Repair after an interrupted dpkg, through the real pkexec and helper. Two parts:
#   1. karmel-vm-flaky: its postinst fails once (a flag file exists), so dpkg leaves it
#      half-configured. Expect: the Preview says "finish karmel-vm-flaky" and installs
#      nothing; Repair configures it once the cause is gone.
#   2. karmel-vm-needs-hello: unpacked with `dpkg -i` while its dependency `hello` is
#      missing (broken dependencies). Expect: the Preview says "install hello"; Repair
#      installs it and configures the package.
# Afterwards dpkg --audit is silent and a Removal is no longer refused as broken.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

FLAG=/var/lib/karmel-vm-flaky-fails

# -- part 1: an interrupted dpkg ---------------------------------------------------
build_deb karmel-vm-flaky
printf '#!/bin/sh\n[ ! -e %s ] || exit 1\n' "$FLAG" > "$WORK/pkg-karmel-vm-flaky/DEBIAN/postinst"
chmod 755 "$WORK/pkg-karmel-vm-flaky/DEBIAN/postinst"
dpkg-deb --build "$WORK/pkg-karmel-vm-flaky" "$WORK/karmel-vm-flaky.deb" >/dev/null

touch "$FLAG"
dpkg -i "$WORK/karmel-vm-flaky.deb" >/dev/null 2>&1 && fail "the flaky package should not have configured"
[ "$(dpkg-query -W -f='${db:Status-Status}' karmel-vm-flaky)" = half-configured ] \
    || fail "karmel-vm-flaky should be half-configured"
dpkg --audit | grep -q karmel-vm-flaky || fail "dpkg --audit should name karmel-vm-flaky"
rm -f "$FLAG"

preview=$(make_repair_plan)
[ "$preview" = "finish karmel-vm-flaky" ] || fail "the Preview showed '$preview', expected only: finish karmel-vm-flaky"

run_helper repair
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
assert_installed karmel-vm-flaky
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"

# A package system that was repaired is not refused as broken any more.
build_deb karmel-vm-after
apt-get install -y -qq "$WORK/karmel-vm-after.deb"
make_plan karmel-vm-after >/dev/null
run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "a Removal after the Repair exited $HELPER_EXIT: $(cat "$WORK/events")"
assert_absent karmel-vm-after

# -- part 2: broken dependencies -----------------------------------------------------
is_installed hello && fail "hello must not be installed before this scenario"
build_deb karmel-vm-needs-hello hello
dpkg -i "$WORK/karmel-vm-needs-hello.deb" >/dev/null 2>&1 && fail "the package should be missing its dependency"

preview=$(make_repair_plan)
echo "$preview" | grep -qx "install hello" || fail "the Preview should install hello, it showed: $preview"
echo "$preview" | grep -q '^remove ' && fail "the Preview should remove nothing, it showed: $preview"

run_helper repair
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
assert_installed hello
assert_installed karmel-vm-needs-hello
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"

apt-get purge -y -qq karmel-vm-needs-hello hello karmel-vm-flaky >/dev/null
rm -f "$FLAG"
echo "repair_interrupted_dpkg: ok"
