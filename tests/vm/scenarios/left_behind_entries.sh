#!/bin/bash
# Left-behind Entries are removed after a Removal, through the real pkexec and helper.
#   karmel-vm-lb ships a unit and a program; the unit is enabled by hand (a link in /etc).
# What the Preview shows and the user confirms. Dangling now:
#   /etc/systemd/system/multi-user.target.wants/karmel-vm-gone.service   dangling link
#   /etc/xdg/autostart/karmel-vm-gone.desktop                            Exec= a missing program
#   ~/.config/mimeapps.list                                              names karmel-vm-gone.desktop (and karmel-vm-keep.desktop, which exists)
# Listed as "will be left dangling by this Removal" (they point into karmel-vm-lb's own files):
#   the enabled karmel-vm-lb.service link, ~/.config/autostart/karmel-vm-lb.desktop (Exec=/usr/bin/karmel-vm-lb)
# Must stay:
#   karmel-vm-masked.service, a mask (a link to /dev/null)
#   ~/.config/autostart/karmel-vm-keep.desktop (its program exists), and the other id in mimeapps.list
# Expect: every listed entry is gone, the mask is still masked, the home-folder autostart file is in the
# user's Trash (moved by the child that dropped to the user, never deleted) and mimeapps.list is still
# owned by the user, systemd was reloaded, and the result line and the History list every entry.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
WANTS=/etc/systemd/system/multi-user.target.wants
as_user() { runuser -u "$USER_NAME" -- "$@"; }

dir="$WORK/pkg-karmel-vm-lb"
mkdir -p "$dir/DEBIAN" "$dir/usr/lib/systemd/system" "$dir/usr/bin"
printf '[Unit]\nDescription=Karmel VM test\n[Service]\nExecStart=/usr/bin/karmel-vm-lb\n[Install]\nWantedBy=multi-user.target\n' \
    > "$dir/usr/lib/systemd/system/karmel-vm-lb.service"
printf '#!/bin/sh\nexec sleep 3600\n' > "$dir/usr/bin/karmel-vm-lb"
chmod 755 "$dir/usr/bin/karmel-vm-lb"
printf 'Package: karmel-vm-lb\nVersion: 1.0\nArchitecture: all\nMaintainer: Karmel VM test <test@example.invalid>\nDescription: Karmel VM test package\n' \
    > "$dir/DEBIAN/control"
dpkg-deb --build "$dir" "$WORK/karmel-vm-lb.deb" >/dev/null
apt-get install -y -qq "$WORK/karmel-vm-lb.deb"
assert_installed karmel-vm-lb

systemctl enable karmel-vm-lb.service >/dev/null 2>&1
[ -L "$WANTS/karmel-vm-lb.service" ] || fail "the unit was not enabled"
ln -s /usr/lib/systemd/system/karmel-vm-gone.service "$WANTS/karmel-vm-gone.service"
systemctl mask karmel-vm-masked.service >/dev/null 2>&1
[ "$(readlink /etc/systemd/system/karmel-vm-masked.service)" = /dev/null ] || fail "the service was not masked"
printf '[Desktop Entry]\nType=Application\nName=Gone\nExec=/opt/karmel-vm-gone/run\n' > /etc/xdg/autostart/karmel-vm-gone.desktop

as_user bash -c '
    cd ~
    mkdir -p .config/autostart .local/share/applications
    printf "[Desktop Entry]\nType=Application\nName=Keep\nExec=/bin/true\n" > .local/share/applications/karmel-vm-keep.desktop
    printf "[Desktop Entry]\nType=Application\nName=LB\nExec=/usr/bin/karmel-vm-lb\n" > .config/autostart/karmel-vm-lb.desktop
    printf "[Desktop Entry]\nType=Application\nName=Keep\nExec=/bin/true\n" > .config/autostart/karmel-vm-keep.desktop
    printf "[Default Applications]\ntext/x-karmel=karmel-vm-gone.desktop;karmel-vm-keep.desktop;\n" > .config/mimeapps.list'

make_plan karmel-vm-lb remove left_behind >/dev/null

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
[ "$(step_outcomes)" = "left_behind:done" ] || fail "unexpected steps: $(step_outcomes)"
assert_absent karmel-vm-lb

# Confirmed entries, and the ones the Removal left dangling, are gone.
for gone in "$WANTS/karmel-vm-gone.service" "$WANTS/karmel-vm-lb.service" \
        /etc/xdg/autostart/karmel-vm-gone.desktop "$USER_HOME/.config/autostart/karmel-vm-lb.desktop"; do
    [ ! -e "$gone" ] && [ ! -L "$gone" ] || fail "$gone is still there"
done
! systemctl is-enabled karmel-vm-lb.service >/dev/null 2>&1 || fail "systemd still has the unit enabled"

[ -f "$USER_HOME/.local/share/Trash/files/karmel-vm-lb.desktop" ] ||
    fail "the autostart file was not moved to the Trash"

# What must stay, stays: the mask, a working autostart entry, the other association.
[ "$(readlink /etc/systemd/system/karmel-vm-masked.service)" = /dev/null ] || fail "the mask was removed"
[ "$(systemctl is-enabled karmel-vm-masked.service 2>/dev/null || true)" = masked ] || fail "the service is no longer masked"
[ -f "$USER_HOME/.config/autostart/karmel-vm-keep.desktop" ] || fail "a working autostart entry was removed"
grep -qx 'text/x-karmel=karmel-vm-keep.desktop;' "$USER_HOME/.config/mimeapps.list" ||
    fail "mimeapps.list is not as expected: $(cat "$USER_HOME/.config/mimeapps.list")"

# The home-folder file was changed as the user, not as root.
[ "$(stat -c %U "$USER_HOME/.config/mimeapps.list")" = "$USER_NAME" ] || fail "mimeapps.list is no longer owned by the user"

# The helper says what it did, and the History keeps the full list.
python3 - "$WORK/events" /var/lib/karmel/history.jsonl <<'PY' || fail "the result or the History does not list the entries"
import json, sys
result = [json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1]
(step,) = [s for s in result["steps"] if s["name"] == "left_behind"]
text = "\n".join(step["cleaned"])
for expected in ("karmel-vm-gone.service", "karmel-vm-gone.desktop", "text/x-karmel: karmel-vm-gone.desktop"):
    assert expected in text, (expected, step)
assert any("karmel-vm-lb.service" in c for c in step["cleaned"]), step
assert not any("masked" in c for c in step["cleaned"]), step
recorded = [json.loads(l) for l in open(sys.argv[2]) if l.strip()]
assert any(r.get("name") == "left_behind" and r["cleaned"] == step["cleaned"] for r in recorded), recorded[-3:]
PY

rm -f /etc/xdg/autostart/karmel-vm-gone.desktop
systemctl unmask karmel-vm-masked.service >/dev/null 2>&1
rm -f "$USER_HOME/.config/autostart/karmel-vm-keep.desktop" "$USER_HOME/.config/mimeapps.list" \
    "$USER_HOME/.local/share/applications/karmel-vm-keep.desktop"
apt-get purge -y -qq karmel-vm-lb >/dev/null
echo "left_behind_entries: ok"
