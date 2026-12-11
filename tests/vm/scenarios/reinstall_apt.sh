#!/bin/bash
# APT Reinstall from the History, through the real pkexec and helper.
# NOT YET RUN: written where lxd is not installed, so check the python-apt install and apt-mark
# assumptions below the first time it runs in a VM.
#   A local repository (no network) offers karmel-vm-rapp, which depends on karmel-vm-rlib.
#   karmel-vm-rapp is installed (rlib comes along automatically), removed through the helper (which
#   writes the History and takes the orphaned rlib with it), then reinstalled from the History.
# Expect: the Preview names rlib as installed along with it; afterwards both are installed, rapp is
# Explicitly Installed and rlib is marked automatic; History has a finished "reinstall" record; a second
# run of the same plan is refused because the item is installed again.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

REPO_DIR=/srv/karmel-vm-repo
LIST=/etc/apt/sources.list.d/karmel-vm.list
cleanup() { rm -f "$LIST"; rm -rf "$REPO_DIR"; apt-get purge -y -qq karmel-vm-rapp karmel-vm-rlib >/dev/null 2>&1 || true; apt-get update -qq >/dev/null 2>&1 || true; }
trap cleanup EXIT

apt-get install -y -qq apt-utils >/dev/null
build_deb karmel-vm-rlib
build_deb karmel-vm-rapp karmel-vm-rlib
install -d "$REPO_DIR"
cp "$WORK/karmel-vm-rlib.deb" "$WORK/karmel-vm-rapp.deb" "$REPO_DIR/"
(cd "$REPO_DIR" && apt-ftparchive packages . > Packages)
echo "deb [trusted=yes] file:$REPO_DIR ./" > "$LIST"
apt-get update -qq >/dev/null

apt-get install -y -qq karmel-vm-rapp >/dev/null
apt-mark showauto karmel-vm-rlib | grep -qx karmel-vm-rlib || fail "karmel-vm-rlib should have come in automatically"
assert_installed karmel-vm-rapp

# Remove it through the helper, as the window would.
make_plan karmel-vm-rapp >/dev/null
run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the removal exited $HELPER_EXIT: $(cat "$WORK/events")"
assert_absent karmel-vm-rapp
assert_absent karmel-vm-rlib

# The Preview of the Reinstall: same repository, rlib comes along.
preview=$(make_reinstall_plan apt karmel-vm-rapp)
grep -qx "dependency karmel-vm-rlib" <<<"$preview" || fail "the Preview did not name karmel-vm-rlib: $preview"
grep -q '^note ' <<<"$preview" && fail "the version did not change, so the Preview should have no note: $preview"

run_helper reinstall
[ "$HELPER_EXIT" -eq 0 ] || fail "the reinstall exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
assert_installed karmel-vm-rapp
assert_installed karmel-vm-rlib
is_auto karmel-vm-rlib || fail "karmel-vm-rlib should be marked automatic after the Reinstall"
is_auto karmel-vm-rapp && fail "karmel-vm-rapp should be Explicitly Installed after the Reinstall"
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"

python3 - <<'PY' || fail "the History has no finished reinstall of karmel-vm-rapp"
import json
records = [json.loads(l) for l in open("/var/lib/karmel/history.jsonl") if l.strip()]
final = [r for r in records if r["record"] == "operation" and r["kind"] == "reinstall" and r["status"] == "done"]
assert final and final[-1]["items"] == ["karmel-vm-rapp"] and final[-1]["source"] == "apt", records
PY

# The same plan again: the item is installed, so the helper refuses it and changes nothing.
run_helper reinstall
[ "$HELPER_EXIT" -eq 2 ] || fail "a second Reinstall should be refused (exit 2), got $HELPER_EXIT: $(cat "$WORK/events")"
assert_installed karmel-vm-rapp

echo "reinstall_apt: ok"
