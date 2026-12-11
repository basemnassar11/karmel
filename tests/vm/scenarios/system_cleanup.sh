#!/bin/bash
# "Clean up system": every Source's Cleanup Steps with no Removal, in one approval, through the real
# pkexec and helper (ADR 0001). NOT YET RUN: written where lxd is not installed, so check the
# snapd and Flatpak assumptions below the first time it runs in a VM.
# Set up (what the Preview must find):
#   APT      karmel-vm-cl-unused   automatically installed, nothing needs it (an Unused Package)
#            karmel-vm-cl-rc       removed but not purged, so its configuration is left (dpkg "rc")
#            a .deb in /var/cache/apt/archives                                   (the package cache)
#   snap     karmel-vm-cl-snap     revision x1 disabled, x2 active                (an old revision)
#   Flatpak  org.karmel.VmClRuntime installed alone in the system AND the user installation
#                                  (a runtime no app uses, in both installations)
#   entries  /etc/xdg/autostart/karmel-vm-cl-gone.desktop and ~/.config/autostart/karmel-vm-cl-gone.desktop,
#            both naming a program that does not exist                            (Left-behind Entries)
#   karmel-vm-cl-keep (installed normally) must survive.
# Expect: one helper run reports done with all six steps done; the unused package is gone, the rc
# package is purged, the cache is empty, snap x1 is gone and x2 is still active, the runtime is gone
# from BOTH Flatpak installations (the user one changed by the child that dropped to the user, so
# nothing in the user's home is owned by root), both autostart entries are gone, the kept package is still
# installed, and the History records one "cleanup" Operation with those steps. A second run of the
# same plan, now that everything is cleaned, is refused as "changed" (the fingerprint) and changes nothing.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
RUNTIME=org.karmel.VmClRuntime
REMOTE=karmel-vm-cl-repo
REPO_DIR="$WORK/flatpak-repo"
as_user() { runuser -u "$USER_NAME" -- env HOME="$USER_HOME" "$@"; }

command -v snap >/dev/null || fail "snapd is not installed in this VM"
snap wait system seed.loaded
command -v mksquashfs >/dev/null || apt-get install -y -qq squashfs-tools >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq flatpak gir1.2-flatpak-1.0
install -m 0644 /root/karmel/tests/vm/make_cleanup_plan.py /srv/karmel-vm/make_cleanup_plan.py
make_cleanup_plan() {  # make_cleanup_plan [STEP ...]: writes $WORK/plan.json, prints what the Preview offered
    as_user env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_cleanup_plan.py "$WORK/plan.json" "$@"
}

# -- APT ---------------------------------------------------------------------------------------------
build_deb karmel-vm-cl-keep
build_deb karmel-vm-cl-unused
build_deb karmel-vm-cl-rc
printf '/etc/karmel-vm-cl-rc.conf\n' > "$WORK/pkg-karmel-vm-cl-rc/DEBIAN/conffiles"
mkdir -p "$WORK/pkg-karmel-vm-cl-rc/etc" && echo conf > "$WORK/pkg-karmel-vm-cl-rc/etc/karmel-vm-cl-rc.conf"
dpkg-deb --build "$WORK/pkg-karmel-vm-cl-rc" "$WORK/karmel-vm-cl-rc.deb" >/dev/null
apt-get install -y -qq "$WORK/karmel-vm-cl-keep.deb" "$WORK/karmel-vm-cl-unused.deb" "$WORK/karmel-vm-cl-rc.deb"
apt-mark auto karmel-vm-cl-unused >/dev/null
apt-get remove -y -qq karmel-vm-cl-rc >/dev/null   # not purged: dpkg state "rc"
[ "$(dpkg-query -W -f='${db:Status-Abbrev}' karmel-vm-cl-rc)" = "rc " ] || fail "karmel-vm-cl-rc should be in the rc state"
cp "$WORK/karmel-vm-cl-keep.deb" /var/cache/apt/archives/karmel-vm-cl-keep_1.0_all.deb

# -- snap: x1 disabled, x2 active ------------------------------------------------------------------------
build_snap_rev() {  # build_snap_rev VERSION
    local dir="$WORK/snap-cl"
    rm -rf "$dir"; mkdir -p "$dir/meta"
    printf 'name: karmel-vm-cl-snap\nversion: "%s"\nsummary: Karmel VM test snap\ndescription: Karmel VM test snap\nbase: core22\nconfinement: strict\n' \
        "$1" > "$dir/meta/snap.yaml"
    mksquashfs "$dir" "$WORK/cl.snap" -noappend -quiet >/dev/null
    snap install --dangerous "$WORK/cl.snap" >/dev/null
}
build_snap_rev 1
build_snap_rev 2
revisions() { snap list --all karmel-vm-cl-snap 2>/dev/null | awk 'NR>1 { print $3, ($NF ~ /disabled/ ? "disabled" : "active") }'; }
[ "$(revisions | grep -c disabled)" = 1 ] || fail "karmel-vm-cl-snap should have one disabled revision: $(revisions)"

# -- Flatpak: a runtime alone, in both installations ---------------------------------------------------------
ARCH=$(flatpak --default-arch)
mkdir -p "$WORK/rt/files/bin" "$WORK/rt/export"
echo hello > "$WORK/rt/files/bin/hello"
printf '[Runtime]\nname=%s\nruntime=%s/%s/1\nsdk=%s/%s/1\n' "$RUNTIME" "$RUNTIME" "$ARCH" "$RUNTIME" "$ARCH" > "$WORK/rt/metadata"
flatpak build-export --runtime "$REPO_DIR" "$WORK/rt" 1 >/dev/null
flatpak build-update-repo "$REPO_DIR" >/dev/null
chmod -R a+rX "$REPO_DIR"
chmod a+x "$WORK"
flatpak --system remote-add --if-not-exists --no-gpg-verify "$REMOTE" "file://$REPO_DIR"
flatpak --system install -y --noninteractive "$REMOTE" "$RUNTIME//1" >/dev/null
as_user flatpak --user remote-add --if-not-exists --no-gpg-verify "$REMOTE" "file://$REPO_DIR"
as_user flatpak --user install -y --noninteractive "$REMOTE" "$RUNTIME//1" >/dev/null

# -- Left-behind Entries -----------------------------------------------------------------------------------------
printf '[Desktop Entry]\nType=Application\nName=Gone\nExec=/opt/karmel-vm-cl-gone/run\n' > /etc/xdg/autostart/karmel-vm-cl-gone.desktop
as_user bash -c 'mkdir -p ~/.config/autostart && printf "[Desktop Entry]\nType=Application\nName=Gone\nExec=/opt/karmel-vm-cl-gone/run\n" > ~/.config/autostart/karmel-vm-cl-gone.desktop'

# -- the Preview offers all of it ---------------------------------------------------------------------------------------
offered=$(make_cleanup_plan)
for expected in "unused_packages karmel-vm-cl-unused" "leftover_config karmel-vm-cl-rc" \
        "package_cache karmel-vm-cl-keep_1.0_all.deb" "old_snap_revisions karmel-vm-cl-snap x1" \
        "unused_runtimes $RUNTIME" "left_behind $USER_HOME/.config/autostart/karmel-vm-cl-gone.desktop" \
        "left_behind /etc/xdg/autostart/karmel-vm-cl-gone.desktop"; do
    grep -qF "$expected" <<<"$offered" || fail "the Preview did not offer '$expected': $offered"
done
[ "$(grep -c "^unused_runtimes $RUNTIME" <<<"$offered")" = 2 ] || fail "the runtime should be offered in both installations: $offered"
grep -q "karmel-vm-cl-snap x2" <<<"$offered" && fail "the Preview offered the current snap revision x2"
grep -q "^unused_packages karmel-vm-cl-keep" <<<"$offered" && fail "the Preview offered a package that is in use"

# -- one approval runs everything ----------------------------------------------------------------------------------------
cp "$WORK/plan.json" "$WORK/plan-before.json"
run_helper cleanup
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
for step in unused_packages leftover_config package_cache old_snap_revisions unused_runtimes left_behind; do
    grep -qx "$step:done" <(step_outcomes | tr ' ' '\n') || fail "step $step did not report done: $(step_outcomes)"
done

assert_absent karmel-vm-cl-unused
[ -z "$(dpkg-query -W -f='${db:Status-Abbrev}' karmel-vm-cl-rc 2>/dev/null || true)" ] || fail "karmel-vm-cl-rc was not purged"
assert_installed karmel-vm-cl-keep
[ -z "$(ls /var/cache/apt/archives/*.deb 2>/dev/null || true)" ] || fail "the package cache was not cleared"
[ "$(revisions)" = "x2 active" ] || fail "only the current snap revision should remain: $(revisions)"
flatpak --system list --columns=application | grep -qx "$RUNTIME" && fail "the system runtime is still installed"
as_user flatpak --user list --columns=application | grep -qx "$RUNTIME" && fail "the user runtime is still installed"
[ -z "$(find "$USER_HOME" -user root 2>/dev/null)" ] || fail "something in the user's home is owned by root"
for gone in /etc/xdg/autostart/karmel-vm-cl-gone.desktop "$USER_HOME/.config/autostart/karmel-vm-cl-gone.desktop"; do
    [ ! -e "$gone" ] || fail "$gone is still there"
done

# One History record of kind "cleanup", finished, with a record per step.
python3 - /var/lib/karmel/history.jsonl <<'PY' || fail "the History does not record the cleanup"
import json, sys
records = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
last = [r for r in records if r["kind"] == "cleanup"]
op = {r["operation"] for r in last}
assert len(op) == 1, op
final = [r for r in last if r["record"] == "operation"][-1]
assert final["status"] == "done", final
steps = {r["name"]: r["outcome"] for r in last if r["record"] == "step"}
for name in ("unused_packages", "leftover_config", "package_cache", "unused_runtimes", "left_behind"):
    assert steps.get(name) == "done", steps
PY

# The same plan again: nothing is left to clean, so the system no longer matches the Preview.
cp "$WORK/plan-before.json" "$WORK/plan.json"
run_helper cleanup
[ "$HELPER_EXIT" -eq 3 ] || fail "a stale plan should be refused as changed (exit 3), got $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = changed ] || fail "expected status changed: $(tail -n1 "$WORK/events")"

apt-get purge -y -qq karmel-vm-cl-keep >/dev/null
snap remove --purge karmel-vm-cl-snap >/dev/null
echo "system_cleanup: ok"
