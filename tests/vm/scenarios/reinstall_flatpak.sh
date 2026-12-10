#!/bin/bash
# Flatpak Reinstall from the History, through the real pkexec and helper and a libflatpak transaction.
# NOT YET RUN: written where lxd is not installed, so check the transaction assumptions (the "ready"
# check allows the app and its runtime, nothing else) the first time it runs in a VM.
# A local repository (no network) offers a tiny runtime and two apps on it:
#   system: org.karmel.VmReSys   (system installation, installed by the helper as root)
#   user:   org.karmel.VmReUser  (the test user's installation, installed only by the child that
#                                 dropped to that user)
# Each is installed, removed through the helper (with its unused runtime), then reinstalled from the
# History. Expect: the app and its runtime are back in that installation only, from the same remote;
# nothing in the user's home is owned by root; a second run of the same plan is refused.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

USER_NAME=karmel-test
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
RUNTIME=org.karmel.VmReRuntime
SYS_APP=org.karmel.VmReSys
USER_APP=org.karmel.VmReUser
REMOTE=karmel-vm-re-repo
REPO_DIR="$WORK/flatpak-repo"

as_user() { runuser -u "$USER_NAME" -- env HOME="$USER_HOME" "$@"; }
trap 'as_user flatpak --user remote-delete --force "$REMOTE" >/dev/null 2>&1 || true; flatpak --system remote-delete --force "$REMOTE" >/dev/null 2>&1 || true' EXIT

DEBIAN_FRONTEND=noninteractive apt-get install -y -qq flatpak gir1.2-flatpak-1.0
install -m 0644 /root/karmel/tests/vm/make_flatpak_plan.py /srv/karmel-vm/make_flatpak_plan.py
make_flatpak_plan() {  # make_flatpak_plan NAME system|user: the Removal plan, as the window would send it
    as_user env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_flatpak_plan.py "$1" "$2" "$WORK/plan.json"
}
have() { flatpak "--$2" list --columns=application | grep -qx "$1"; }  # have ID system|user, as root
have_user() { as_user flatpak --user list --columns=application | grep -qx "$1"; }
expect_done() {
    [ "$HELPER_EXIT" -eq 0 ] || fail "the helper exited $HELPER_EXIT: $(cat "$WORK/events")"
    [ "$(last_event_status)" = done ] || fail "the helper did not report done: $(tail -n1 "$WORK/events")"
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
as_user flatpak --user remote-add --if-not-exists --no-gpg-verify "$REMOTE" "file://$REPO_DIR"
flatpak --system install -y --noninteractive "$REMOTE" "$SYS_APP//stable" >/dev/null
as_user flatpak --user install -y --noninteractive "$REMOTE" "$USER_APP//stable" >/dev/null

# -- the system app: removed, then reinstalled in the root helper ---------------------------------------
make_flatpak_plan "$SYS_APP" system >/dev/null
run_helper
expect_done
have "$SYS_APP" system && fail "$SYS_APP should be gone"
have "$RUNTIME" system && fail "the unused system runtime should have gone with it"

preview=$(make_reinstall_plan flatpak "$SYS_APP")
grep -q "^install $SYS_APP .* $REMOTE\$" <<<"$preview" || fail "the Preview did not name the remote: $preview"
run_helper reinstall
expect_done
have "$SYS_APP" system || fail "$SYS_APP should be installed again"
have "$RUNTIME" system || fail "its runtime should have come back with it"
have_user "$USER_APP" || fail "the user's app was touched by a system Reinstall"
run_helper reinstall
[ "$HELPER_EXIT" -eq 2 ] || fail "a second Reinstall should be refused (exit 2), got $HELPER_EXIT: $(cat "$WORK/events")"

# -- the user app: removed, then reinstalled by the child that dropped to the user ----------------------
make_flatpak_plan "$USER_APP" user >/dev/null
run_helper
expect_done
have_user "$USER_APP" && fail "$USER_APP should be gone"

make_reinstall_plan flatpak "$USER_APP" >/dev/null
run_helper reinstall
expect_done
have_user "$USER_APP" || fail "$USER_APP should be installed again"
have_user "$RUNTIME" || fail "its runtime should have come back with it"
not_owned=$(find "$USER_HOME" ! -user "$USER_NAME")
[ -z "$not_owned" ] || fail "these entries in the user's home are not owned by $USER_NAME: $not_owned"

python3 - <<'PY' || fail "the History does not show both finished Reinstalls"
import json
records = [json.loads(l) for l in open("/var/lib/karmel/history.jsonl") if l.strip()]
done = [r for r in records if r["record"] == "operation" and r["kind"] == "reinstall" and r["status"] == "done"]
assert [r["items"][0].split("/")[1] for r in done][-2:] == ["org.karmel.VmReSys", "org.karmel.VmReUser"], done
PY

as_user flatpak --user uninstall -y --noninteractive "$USER_APP" "$RUNTIME" >/dev/null || true
flatpak --system uninstall -y --noninteractive "$SYS_APP" "$RUNTIME" >/dev/null || true
echo "reinstall_flatpak: ok"
