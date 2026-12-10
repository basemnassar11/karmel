#!/bin/bash
# Flatpak Removal and unused-runtime cleanup, through the real pkexec and helper (ADR 0001).
# A local repository (no network) offers a tiny runtime and two apps on it:
#   system: org.karmel.VmSysApp  (system installation, changed by the helper as root)
#   user:   org.karmel.VmUserApp (the test user's installation, changed only by the child that
#                                 dropped to that user)
# Expect, for each: the app and the runtime nothing uses any more are uninstalled in that
# installation only; the other installation is untouched; a user Removal leaves nothing owned
# by root in the user's home and moves the ticked ~/.var/app folder to the user's Trash; and a
# runtime an app still runs on is refused by the helper, even from a plan the Preview refused.
# NOTE: written but not yet run in a VM (lxd was not available when it was written).
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
RUNTIME=org.karmel.VmRuntime
SYS_APP=org.karmel.VmSysApp
USER_APP=org.karmel.VmUserApp
REMOTE=karmel-vm-repo
REPO_DIR="$WORK/flatpak-repo"

as_user() { runuser -u "$USER_NAME" -- env HOME="$USER_HOME" "$@"; }

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq flatpak gir1.2-flatpak-1.0
install -m 0644 /root/karmel/tests/vm/make_flatpak_plan.py /srv/karmel-vm/make_flatpak_plan.py
make_flatpak_plan() {  # make_flatpak_plan [--force] NAME system|user [USER_DATA_FOLDER...]
    local force=()
    [ "$1" != --force ] || { force=(--force); shift; }
    as_user env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_flatpak_plan.py "${force[@]}" "$1" "$2" "$WORK/plan.json" "${@:3}"
}

# -- a local repository: one runtime, two apps on it ------------------------------------------------
ARCH=$(flatpak --default-arch)
build_app() {  # build_app DIR ID KIND(runtime|app)
    mkdir -p "$1/files/bin" "$1/export"
    echo hello > "$1/files/bin/hello"
    if [ "$3" = runtime ]; then
        printf '[Runtime]\nname=%s\nruntime=%s/%s/1\nsdk=%s/%s/1\n' "$2" "$2" "$ARCH" "$2" "$ARCH" > "$1/metadata"
        flatpak build-export --runtime "$REPO_DIR" "$1" 1 >/dev/null
    else
        printf '[Application]\nname=%s\nruntime=%s/%s/1\nsdk=%s/%s/1\ncommand=hello\n' \
            "$2" "$RUNTIME" "$ARCH" "$RUNTIME" "$ARCH" > "$1/metadata"
        flatpak build-export "$REPO_DIR" "$1" stable >/dev/null
    fi
}
build_app "$WORK/rt" "$RUNTIME" runtime
build_app "$WORK/sys" "$SYS_APP" app
build_app "$WORK/usr" "$USER_APP" app
flatpak build-update-repo "$REPO_DIR" >/dev/null
chmod -R a+rX "$REPO_DIR"
chmod a+x "$WORK"

flatpak --system remote-add --if-not-exists --no-gpg-verify "$REMOTE" "file://$REPO_DIR"
flatpak --system install -y --noninteractive "$REMOTE" "$SYS_APP//stable" >/dev/null
as_user flatpak --user remote-add --if-not-exists --no-gpg-verify "$REMOTE" "file://$REPO_DIR"
as_user flatpak --user install -y --noninteractive "$REMOTE" "$USER_APP//stable" >/dev/null
flatpak --system list --columns=application | grep -qx "$RUNTIME" || fail "the system runtime was not installed"
as_user flatpak --user list --columns=application | grep -qx "$RUNTIME" || fail "the user runtime was not installed"

as_user bash -c 'mkdir -p ~/.var/app/'"$USER_APP"'/data && echo mine > ~/.var/app/'"$USER_APP"'/data/state'

check_done() {  # check_done: the helper's last line says done
    [ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
    [ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
}

# -- a runtime an app still runs on is refused, by the Preview and by the helper alone ----------------
if make_flatpak_plan "$RUNTIME" user >/dev/null 2>&1; then fail "the Preview should refuse removing a runtime an app uses"; fi
make_flatpak_plan --force "$RUNTIME" user >/dev/null
run_helper
[ "$HELPER_EXIT" -eq 2 ] || fail "the helper should refuse a runtime in use (exit 2), got $HELPER_EXIT: $(cat "$WORK/events")"
as_user flatpak --user list --columns=application | grep -qx "$RUNTIME" || fail "the runtime in use was uninstalled"

# -- the system app: removed as root, with the runtime nothing else uses -------------------------------
unused=$(make_flatpak_plan "$SYS_APP" system)
[ "$unused" = "$RUNTIME" ] || fail "the Preview offered '$unused', expected the unused runtime $RUNTIME"
run_helper
check_done
flatpak --system list --columns=application | grep -qx "$SYS_APP" && fail "$SYS_APP is still installed"
flatpak --system list --columns=application | grep -qx "$RUNTIME" && fail "the unused system runtime is still installed"
as_user flatpak --user list --columns=application | grep -qx "$USER_APP" || fail "the user's app was touched by a system Removal"
as_user flatpak --user list --columns=application | grep -qx "$RUNTIME" || fail "the user's runtime was touched by a system Removal"

# -- the user app: removed by the child that dropped to the user, its folder to the Trash ------------
unused=$(make_flatpak_plan "$USER_APP" user "$USER_HOME/.var/app/$USER_APP")
[ "$unused" = "$RUNTIME" ] || fail "the Preview offered '$unused', expected the unused runtime $RUNTIME"
run_helper
check_done
as_user flatpak --user list --columns=application | grep -qx "$USER_APP" && fail "$USER_APP is still installed"
as_user flatpak --user list --columns=application | grep -qx "$RUNTIME" && fail "the unused user runtime is still installed"

# Everything in the user's home still belongs to the user: nothing there was changed as root.
not_owned=$(find "$USER_HOME" ! -user "$USER_NAME")
[ -z "$not_owned" ] || fail "these entries in the user's home are not owned by $USER_NAME: $not_owned"
[ ! -e "$USER_HOME/.var/app/$USER_APP" ] || fail "the ticked folder is still in place"
[ "$(cat "$USER_HOME/.local/share/Trash/files/$USER_APP/data/state")" = mine ] || fail "the folder is not in the user's Trash"

python3 - "$WORK/events" <<'PY' || fail "the result line does not describe the removal"
import json, sys
result = [json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1]
assert result["removed"] == ["org.karmel.VmUserApp"], result
assert [(s["name"], s["outcome"], s["cleaned"]) for s in result["steps"]] == [("unused_runtimes", "done", ["org.karmel.VmRuntime"])], result
assert result["trash_note"] == "moved to Trash; empty Trash to free it", result
PY

as_user flatpak --user remote-delete --force "$REMOTE" || true
flatpak --system remote-delete --force "$REMOTE" || true
echo "flatpak_removal: ok"
