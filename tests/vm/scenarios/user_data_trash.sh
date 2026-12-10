#!/bin/bash
# Leftover User Data is moved to the user's Trash by a child that dropped to the user,
# through the real pkexec and helper (ADR 0001).
#   ticked:     ~/.config/karmel-vm-data     (matches the package name exactly)
#   unticked:   ~/.cache/karmel-vm-data      (offered, but the user left it unticked)
#   not offered: ~/.config/karmel-vm-data-x  (a longer name, never matched)
#   swapped:    ~/.local/share/karmel-vm-data is a real folder in the Preview, then the user
#               swaps in a symlink to a folder outside home before the helper runs.
# Expect: the ticked folder is in the user's Trash, everything in the Trash owned by the
# user (not root), the others untouched, the symlink not followed, the summary says so.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
TRASH="$USER_HOME/.local/share/Trash"
OUTSIDE=$(mktemp -d)  # not in the home folder; root-owned, so only a root process could touch it
echo precious > "$OUTSIDE/keep"

as_user() { runuser -u "$USER_NAME" -- "$@"; }

build_deb karmel-vm-data
apt-get install -y -qq "$WORK/karmel-vm-data.deb"
assert_installed karmel-vm-data

as_user bash -c '
    cd ~
    mkdir -p .config/karmel-vm-data .cache/karmel-vm-data .config/karmel-vm-data-x .local/share/karmel-vm-data
    echo mine > .config/karmel-vm-data/state
    echo cache > .cache/karmel-vm-data/state
    echo other > .config/karmel-vm-data-x/state
    echo swap > .local/share/karmel-vm-data/state'

make_plan karmel-vm-data remove_completely \
    "$USER_HOME/.config/karmel-vm-data" "$USER_HOME/.local/share/karmel-vm-data" >/dev/null

# After the Preview, the user (or an attacker running as them) swaps a folder for a link.
rm -rf "$USER_HOME/.local/share/karmel-vm-data"
ln -s "$OUTSIDE" "$USER_HOME/.local/share/karmel-vm-data"
chown -h "$USER_NAME" "$USER_HOME/.local/share/karmel-vm-data"

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
assert_absent karmel-vm-data

# The ticked folder is gone from its place and in the user's Trash, with its content.
[ ! -e "$USER_HOME/.config/karmel-vm-data" ] || fail "the ticked folder is still in place"
[ "$(cat "$TRASH/files/karmel-vm-data/state")" = mine ] || fail "the folder is not in the user's Trash"
grep -qx "Path=$USER_HOME/.config/karmel-vm-data" "$TRASH/info/karmel-vm-data.trashinfo" \
    || fail "the Trash has no record of where the folder came from"

# Everything the helper made in the Trash belongs to the user: it was moved as the user, not by root.
not_owned=$(find "$USER_HOME/.local/share/Trash" ! -user "$USER_NAME" -o ! -group "$(id -gn "$USER_NAME")")
[ -z "$not_owned" ] || fail "these Trash entries are not owned by $USER_NAME: $not_owned"

# What was not ticked, or not offered, is untouched; the swapped-in link was not followed.
[ "$(cat "$USER_HOME/.cache/karmel-vm-data/state")" = cache ] || fail "the unticked folder was touched"
[ "$(cat "$USER_HOME/.config/karmel-vm-data-x/state")" = other ] || fail "another folder was touched"
[ -L "$USER_HOME/.local/share/karmel-vm-data" ] || fail "the symlink was replaced"
[ "$(cat "$OUTSIDE/keep")" = precious ] || fail "the symlink was followed out of the home folder"
[ ! -e "$TRASH/files/keep" ] || fail "the file outside the home folder was trashed"

# The helper says what it did, in the words the user sees.
python3 - "$WORK/events" <<'PY' || fail "the result line does not describe the Trash move"
import json, sys
result = [json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1]
assert result["trash_note"] == "moved to Trash; empty Trash to free it", result
assert len(result["trashed"]) == 1 and result["trashed"][0].endswith("/.config/karmel-vm-data"), result
assert [f["path"].endswith("/.local/share/karmel-vm-data") for f in result["user_data_failed"]] == [True], result
PY

rm -rf "$OUTSIDE" "$USER_HOME/.cache/karmel-vm-data" "$USER_HOME/.config/karmel-vm-data-x" \
    "$USER_HOME/.local/share/karmel-vm-data"
echo "user_data_trash: ok"
