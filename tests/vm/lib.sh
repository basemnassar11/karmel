# Shared by the scenarios; they run inside the VM as root and `source` this file.
# A scenario exits non-zero (through `fail`) when a check does not hold.
# Scenarios share one VM, so each uses package names of its own and removes what it adds.
set -euo pipefail

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
chown karmel-test "$WORK"  # the unprivileged test user writes the plan here
HELPER=/usr/libexec/karmel/karmel-helper

fail() { echo "FAIL: $*" >&2; exit 1; }

is_installed() { [ "$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null || true)" = installed ]; }
assert_installed() { is_installed "$1" || fail "$1 should be installed"; }
assert_absent() { ! is_installed "$1" || fail "$1 should not be installed"; }
is_auto() { apt-mark showauto "$1" | grep -qx "$1"; }

# build_deb NAME [DEPENDS]: a tiny deb in $WORK/NAME.deb that owns /usr/share/NAME/file.
build_deb() {
    local name=$1 depends=${2:-} dir="$WORK/pkg-$1"
    mkdir -p "$dir/DEBIAN" "$dir/usr/share/$name"
    echo "$name" > "$dir/usr/share/$name/file"
    {
        printf 'Package: %s\nVersion: 1.0\nArchitecture: all\nMaintainer: Karmel VM test <test@example.invalid>\n' "$name"
        [ -z "$depends" ] || printf 'Depends: %s\n' "$depends"
        printf 'Description: Karmel VM test package\n'
    } > "$dir/DEBIAN/control"
    dpkg-deb --build "$dir" "$WORK/$name.deb" >/dev/null
}

# make_plan NAME [MODE [ARG ...]]: confirm the Preview of removing NAME as the test user (MODE is
# remove or remove_completely). Each ARG ticks something: a Leftover User Data folder (starts
# with /) or a Cleanup Step by its helper name (see make_plan.py).
# Writes $WORK/plan.json; prints the Orphaned Dependencies the Preview listed.
make_plan() {
    runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_plan.py "$1" "$WORK/plan.json" "${@:2}"
}

# make_repair_plan: confirm the Preview of a Repair as the test user. Writes $WORK/plan.json;
# prints one line per thing the Preview showed ("finish NAME", "install NAME", "remove NAME").
make_repair_plan() {
    runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_repair_plan.py "$WORK/plan.json"
}

# make_file_plan SOURCE NAME [MODE]: confirm the Preview of removing an AppImage or Manual Install
# (SOURCE is appimage or manual) as the test user. Writes $WORK/plan.json; prints what the Preview
# showed: "trash PATH" or "delete PATH" per file, then "freed N" and "trashed N".
make_file_plan() {
    runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
        python3 /srv/karmel-vm/make_file_plan.py "$1" "$2" "$WORK/plan.json" "${@:3}"
}

# run_helper [ACTION]: send $WORK/plan.json through the real pkexec to the installed helper, as
# the test user (ACTION is remove unless given). Leaves the JSON lines in $WORK/events and sets HELPER_EXIT.
run_helper() {
    HELPER_EXIT=0
    runuser -u karmel-test -- pkexec --disable-internal-agent "$HELPER" "${1:-remove}" \
        < "$WORK/plan.json" > "$WORK/events" || HELPER_EXIT=$?
}

# step_outcomes: "name:outcome" for each Cleanup Step in the helper's final result line.
step_outcomes() {
    python3 -c 'import json,sys; r=[json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1]; print(*("%s:%s" % (s["name"], s["outcome"]) for s in r.get("steps", [])))' "$WORK/events"
}

# make_reinstall_plan SOURCE ITEM [--restore]: confirm the Preview of reinstalling ITEM (a package, a
# snap, or a Flatpak app id; SOURCE is apt, snap or flatpak) as the test user, from the newest finished
# removal of it in the History. Writes $WORK/plan.json; prints the Preview (see make_reinstall_plan.py).
make_reinstall_plan() {
    install -d -m 0755 /srv/karmel-vm
    install -m 0644 /root/karmel/tests/vm/make_reinstall_plan.py /srv/karmel-vm/make_reinstall_plan.py
    runuser -u karmel-test -- env HOME="$(getent passwd karmel-test | cut -d: -f6)" PYTHONPATH=/usr/lib/karmel \
        PYTHONDONTWRITEBYTECODE=1 python3 /srv/karmel-vm/make_reinstall_plan.py "$1" "$2" "$WORK/plan.json" "${@:3}"
}

# last_event_status: the "status" of the helper's final result line.
last_event_status() {
    python3 -c 'import json,sys; print([json.loads(l) for l in open(sys.argv[1]) if l.strip()][-1]["status"])' "$WORK/events"
}
