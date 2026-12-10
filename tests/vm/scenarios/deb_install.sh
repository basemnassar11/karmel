#!/bin/bash
# The .deb on a clean machine (ticket #47): build it, install it with apt (so its Depends are
# resolved from the archive), check what landed and who owns it, check that polkit's policy names
# the helper where the package put it, run the launcher, make a real Removal through the real
# pkexec and the installed helper, then remove the package again.
# provision.sh installed the dev copy of the helper and policy first; this scenario takes it off
# (the .deb owns the same paths) and puts it back at the end, so later scenarios still find it.
# Written, not yet run: lxd was not installed where it was written.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"
export DEBIAN_FRONTEND=noninteractive
POLICY_ID=io.github.basemnassar11.Karmel.remove
SRC=/root/karmel

restore_dev_install() {
    if is_installed karmel; then apt-get purge -y -qq karmel >/dev/null || true; fi
    "$SRC/scripts/dev-install-helper.sh" >/dev/null || true
    rm -rf "$WORK"
}
trap restore_dev_install EXIT

"$SRC/scripts/dev-install-helper.sh" --uninstall >/dev/null
[ ! -e "$HELPER" ] || fail "the dev helper is still installed"

apt-get install -y -qq debhelper dpkg-dev xvfb >/dev/null
mkdir -p "$WORK/build"
cp -a "$SRC" "$WORK/build/karmel-src"
(cd "$WORK/build/karmel-src" && dpkg-buildpackage -us -uc -b >/dev/null 2>&1) || fail "dpkg-buildpackage failed"
DEB=$(ls "$WORK"/build/karmel_*_all.deb)

# Depends are resolved by apt from the archive: this is the "clean machine" part.
apt-get install -y -qq "$DEB" >/dev/null || fail "apt could not install $DEB"
assert_installed karmel
for dep in gir1.2-flatpak-1.0 gir1.2-adw-1 python3-apt python3-gi pkexec polkitd; do
    assert_installed "$dep"
done

# Root-owned, and not writable by anyone else: polkit runs the helper as root.
for f in "$HELPER" /usr/share/polkit-1/actions/io.github.basemnassar11.Karmel.policy /usr/bin/karmel; do
    [ "$(stat -c '%U:%G' "$f")" = root:root ] || fail "$f is not owned by root:root"
    perm=$(stat -c '%A' "$f")
    [ "${perm:5:1}${perm:8:1}" = -- ] || fail "$f is writable by group or others ($perm)"
done
[ "$(stat -c '%U' /usr/lib/karmel/karmel/helper/main.py)" = root ] || fail "the package is not owned by root"

# polkit reads the policy and ties it to the helper where the package put it.
pkaction --action-id "$POLICY_ID" --verbose | grep -q "exec.path.*$HELPER\$" ||
    fail "polkit's $POLICY_ID does not name $HELPER: $(pkaction --action-id "$POLICY_ID" --verbose)"

# The launcher starts (under a virtual display, as the unprivileged user) and shows its window.
runuser -u karmel-test -- env HOME="$(getent passwd karmel-test | cut -d: -f6)" \
    xvfb-run -a /usr/bin/karmel --smoke-test || fail "karmel --smoke-test exited $?"

# A real Removal: the plan is made by the installed package, run by the installed helper via pkexec.
build_deb karmel-vm-deb-app
apt-get install -y -qq "$WORK/karmel-vm-deb-app.deb" >/dev/null
make_plan karmel-vm-deb-app >/dev/null
run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the installed helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
assert_absent karmel-vm-deb-app

# Removing Karmel takes everything it installed.
apt-get purge -y -qq karmel >/dev/null
assert_absent karmel
for f in "$HELPER" /usr/bin/karmel /usr/lib/karmel /usr/share/polkit-1/actions/io.github.basemnassar11.Karmel.policy; do
    [ ! -e "$f" ] || fail "$f is still there after purging karmel"
done
dpkg --audit | grep -q . && fail "dpkg reports a broken state: $(dpkg --audit)"
echo "deb_install: ok"
