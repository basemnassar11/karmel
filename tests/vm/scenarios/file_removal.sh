#!/bin/bash
# AppImage and Manual Install Removal, through the real pkexec and helper (ADR 0001).
#   1. An AppImage with a launcher, an autostart entry and an icon, all in the test user's home:
#      everything goes to the user's Trash, moved by the user (not root); a launcher that is not
#      the AppImage's stays; the Preview did not count the Trash as space freed.
#   2. A Manual Install in /opt with a system launcher, an icon and a bundled uninstall script:
#      the directory, launcher and icon are deleted for good as root and nothing is in any Trash;
#      the uninstall script is never run; the desktop database is refreshed; a package's own
#      launcher that starts the same program is left alone.
#   3. Plans the helper must refuse, each leaving everything as it was: a directory in /opt a
#      package owns, a symlink in /opt, /etc/passwd as an AppImage, a home folder swapped for a
#      symlink after the Preview.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
TRASH="$USER_HOME/.local/share/Trash"
OUTSIDE=$(mktemp -d)  # root-owned and outside every home: only a root process could touch it
echo precious > "$OUTSIDE/keep"
chmod 755 "$OUTSIDE"
MARKER=/root/karmel-vm-uninstaller-ran

as_user() { runuser -u "$USER_NAME" -- "$@"; }

# result_field NAME: a field of the helper's final result line, as JSON.
result_field() {
    python3 -c 'import json,sys; print(json.dumps([json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1].get(sys.argv[2])))' \
        "$WORK/events" "$1"
}

# tamper PLAN_FILE KEY JSON: replace one field of the plan, as an attacker's plan would.
tamper() {
    python3 -c 'import json,sys; p=json.load(open(sys.argv[1])); p[sys.argv[2]]=json.loads(sys.argv[3]); open(sys.argv[1],"w").write(json.dumps(p)+"\n")' \
        "$1" "$2" "$3"
}

# ---------------------------------------------------------------- 1. an AppImage (all in home)
as_user bash -c '
    cd ~
    mkdir -p Applications .local/share/applications .config/autostart .local/share/icons
    printf "\x7fELF\x02\x01\x01\x00AI\x02payload" > Applications/KarmelVm.AppImage
    chmod 755 Applications/KarmelVm.AppImage
    printf "[Desktop Entry]\nType=Application\nName=KarmelVm\nExec=$HOME/Applications/KarmelVm.AppImage\nIcon=karmelvm\n" \
        > .local/share/applications/karmelvm.desktop
    printf "[Desktop Entry]\nType=Application\nName=KarmelVm\nExec=$HOME/Applications/KarmelVm.AppImage --tray\n" \
        > .config/autostart/karmelvm.desktop
    printf "[Desktop Entry]\nType=Application\nName=Unrelated\nExec=/bin/true\n" \
        > .local/share/applications/karmelvm-unrelated.desktop
    echo icon > .local/share/icons/karmelvm.png'

preview=$(make_file_plan appimage KarmelVm)
echo "$preview" | grep -qx "trash $USER_HOME/Applications/KarmelVm.AppImage" || fail "the Preview does not trash the AppImage: $preview"
echo "$preview" | grep -qx "freed 0" || fail "the Preview counted the Trash as space freed: $preview"
echo "$preview" | grep -q "^delete " && fail "the Preview would delete something in home for good: $preview"

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"

for gone in Applications/KarmelVm.AppImage .local/share/applications/karmelvm.desktop \
            .config/autostart/karmelvm.desktop .local/share/icons/karmelvm.png; do
    [ ! -e "$USER_HOME/$gone" ] || fail "$gone is still in place"
done
[ -e "$USER_HOME/.local/share/applications/karmelvm-unrelated.desktop" ] || fail "an unrelated launcher was removed"
[ -e "$TRASH/files/KarmelVm.AppImage" ] || fail "the AppImage is not in the user's Trash"
grep -qx "Path=$USER_HOME/Applications/KarmelVm.AppImage" "$TRASH/info/KarmelVm.AppImage.trashinfo" \
    || fail "the Trash has no record of where the AppImage came from"
not_owned=$(find "$TRASH" ! -user "$USER_NAME" -o ! -group "$(id -gn "$USER_NAME")")
[ -z "$not_owned" ] || fail "these Trash entries are not owned by $USER_NAME: $not_owned"
[ "$(result_field space_freed)" = 0 ] || fail "space_freed should be 0 for files in the Trash"
[ "$(result_field trash_note)" = '"moved to Trash; empty Trash to free it"' ] || fail "the summary lacks the Trash note"
echo "appimage: ok"

# ------------------------------------------------------- 2. a Manual Install (/opt, system launcher)
mkdir -p /opt/karmel-vm-opt/bin /usr/local/share/applications /usr/local/share/icons
head -c 200000 /dev/zero > /opt/karmel-vm-opt/bin/tool
printf '#!/bin/sh\ntouch %s\n' "$MARKER" > /opt/karmel-vm-opt/uninstall.sh
chmod 755 /opt/karmel-vm-opt/uninstall.sh
printf '[Desktop Entry]\nType=Application\nName=KarmelVmOpt\nExec=/opt/karmel-vm-opt/bin/tool\nIcon=karmel-vm-opt\nMimeType=x-scheme-handler/karmelvmopt;\n' \
    > /usr/local/share/applications/karmel-vm-opt.desktop
echo icon > /usr/local/share/icons/karmel-vm-opt.png
update-desktop-database /usr/local/share/applications
grep -q karmel-vm-opt /usr/local/share/applications/mimeinfo.cache || fail "the fixture desktop database does not list the launcher"

# A package's own launcher that starts the same program must survive.
build_deb karmel-vm-owner
mkdir -p "$WORK/pkg-karmel-vm-owner/usr/share/applications" "$WORK/pkg-karmel-vm-owner/opt/karmel-vm-owned"
printf '[Desktop Entry]\nType=Application\nName=Owned\nExec=/opt/karmel-vm-opt/bin/tool\n' \
    > "$WORK/pkg-karmel-vm-owner/usr/share/applications/karmel-vm-owned.desktop"
echo owned > "$WORK/pkg-karmel-vm-owner/opt/karmel-vm-owned/file"
dpkg-deb --build "$WORK/pkg-karmel-vm-owner" "$WORK/karmel-vm-owner.deb" >/dev/null
apt-get install -y -qq "$WORK/karmel-vm-owner.deb"

preview=$(make_file_plan manual karmel-vm-opt)
echo "$preview" | grep -qx "delete /opt/karmel-vm-opt" || fail "the Preview does not delete the /opt directory: $preview"
echo "$preview" | grep -qx "delete /usr/local/share/applications/karmel-vm-opt.desktop" || fail "the Preview lacks the launcher: $preview"
echo "$preview" | grep -q "karmel-vm-owned.desktop" && fail "the Preview offers a package's launcher: $preview"
cp "$WORK/plan.json" "$WORK/opt-plan.json"

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
for gone in /opt/karmel-vm-opt /usr/local/share/applications/karmel-vm-opt.desktop /usr/local/share/icons/karmel-vm-opt.png; do
    [ ! -e "$gone" ] || fail "$gone is still there"
done
[ ! -e "$MARKER" ] || fail "the bundled uninstall script was run"
[ -e /usr/share/applications/karmel-vm-owned.desktop ] && [ -e /opt/karmel-vm-owned/file ] || fail "a package's files were removed"
! grep -q karmel-vm-opt /usr/local/share/applications/mimeinfo.cache || fail "the desktop database still lists the removed launcher"
[ -z "$(find / -xdev -path '*Trash*' -name 'karmel-vm-opt*' 2>/dev/null)" ] || fail "something deleted by root went to a Trash"
echo "manual: ok"

# --------------------------------------------------------------------------- 3. what is refused
refuses() {  # refuses WHY: the helper must have refused the plan in $WORK/plan.json
    run_helper
    [ "$HELPER_EXIT" -eq 2 ] || fail "$1: the helper exited $HELPER_EXIT, expected 2 (refused): $(tail -n1 "$WORK/events")"
    [ "$(last_event_status)" = refused ] || fail "$1: the helper did not say refused"
}

# A package owns /opt/karmel-vm-owned, so no plan may name it.
cp "$WORK/opt-plan.json" "$WORK/plan.json"
tamper "$WORK/plan.json" items '["/opt/karmel-vm-owned"]'
tamper "$WORK/plan.json" cleanup_files '[]'
refuses "a package-owned /opt directory"
[ -e /opt/karmel-vm-owned/file ] || fail "the package's /opt directory was removed"

# A symlink in /opt is never followed.
ln -s "$OUTSIDE" /opt/karmel-vm-link
cp "$WORK/opt-plan.json" "$WORK/plan.json"
tamper "$WORK/plan.json" items '["/opt/karmel-vm-link"]'
tamper "$WORK/plan.json" cleanup_files '[]'
refuses "a symlink in /opt"
[ "$(cat "$OUTSIDE/keep")" = precious ] || fail "the symlink in /opt was followed"
rm -f /opt/karmel-vm-link

# /etc/passwd is not an AppImage, and not in the user's home.
as_user bash -c 'cd ~ && printf "\x7fELF\x02\x01\x01\x00AI\x02payload" > Applications/KarmelVm2.AppImage'
make_file_plan appimage KarmelVm2 >/dev/null
tamper "$WORK/plan.json" items '["/etc/passwd"]'
refuses "/etc/passwd as an AppImage"
[ -s /etc/passwd ] || fail "/etc/passwd is gone"

# A file in the home folder that is not an AppImage is refused too.
as_user bash -c 'cd ~ && echo private > Documents-secret.txt'
make_file_plan appimage KarmelVm2 >/dev/null
tamper "$WORK/plan.json" items "[\"$USER_HOME/Documents-secret.txt\"]"
refuses "a home file that is not an AppImage"
[ "$(cat "$USER_HOME/Documents-secret.txt")" = private ] || fail "the secret file was touched"

# After the Preview, the user's Applications folder is swapped for a link to a folder outside home.
make_file_plan appimage KarmelVm2 >/dev/null
as_user mv "$USER_HOME/Applications/KarmelVm2.AppImage" "$USER_HOME/KarmelVm2.AppImage.moved"
rm -rf "$USER_HOME/Applications"
cp "$USER_HOME/KarmelVm2.AppImage.moved" "$OUTSIDE/KarmelVm2.AppImage"
chmod 644 "$OUTSIDE/KarmelVm2.AppImage"
ln -s "$OUTSIDE" "$USER_HOME/Applications"
chown -h "$USER_NAME" "$USER_HOME/Applications"
refuses "a home folder swapped for a symlink"
[ -e "$OUTSIDE/KarmelVm2.AppImage" ] && [ "$(cat "$OUTSIDE/keep")" = precious ] || fail "the symlink was followed out of the home folder"
[ ! -e "$TRASH/files/KarmelVm2.AppImage" ] || fail "a file outside the home folder was trashed"

rm -rf "$OUTSIDE" "$USER_HOME/Applications" "$USER_HOME/KarmelVm2.AppImage.moved" "$USER_HOME/Documents-secret.txt"
apt-get purge -y -qq karmel-vm-owner >/dev/null
echo "file_removal: ok"
