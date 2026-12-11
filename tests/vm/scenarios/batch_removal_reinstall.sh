#!/bin/bash
# Cross-Source batch Removal (APT + Manual Install in /opt) and individual APT Reinstall,
# through the real pkexec and helper.
source "$(dirname "${BASH_SOURCE[0]}")/../lib.sh"

REPO_DIR=/srv/karmel-vm-batch-repo
LIST=/etc/apt/sources.list.d/karmel-vm-batch.list
OPT_DIR=/opt/karmel-vm-manual
cleanup() {
    rm -f "$LIST"
    rm -rf "$REPO_DIR" "$OPT_DIR"
    apt-get purge -y -qq karmel-vm-bapp karmel-vm-blib >/dev/null 2>&1 || true
    apt-get update -qq >/dev/null 2>&1 || true
}
trap cleanup EXIT

apt-get install -y -qq apt-utils >/dev/null
build_deb karmel-vm-blib
build_deb karmel-vm-bapp karmel-vm-blib
install -d "$REPO_DIR" "$OPT_DIR"
cp "$WORK/karmel-vm-blib.deb" "$WORK/karmel-vm-bapp.deb" "$REPO_DIR/"
(cd "$REPO_DIR" && apt-ftparchive packages . > Packages)
echo "deb [trusted=yes] file:$REPO_DIR ./" > "$LIST"
apt-get update -qq >/dev/null

apt-get install -y -qq karmel-vm-bapp >/dev/null
printf '#!/bin/sh\necho manual\n' > "$OPT_DIR/run"
chmod +x "$OPT_DIR/run"

assert_installed karmel-vm-bapp
[ -d "$OPT_DIR" ] || fail "$OPT_DIR should exist"

runuser -u karmel-test -- env PYTHONPATH=/usr/lib/karmel PYTHONDONTWRITEBYTECODE=1 \
    python3 - "$WORK/plan.json" <<'PY'
import sys
from pathlib import Path
from karmel.backends.apt import AptBackend
from karmel.backends.manual import ManualInstallBackend
from karmel.core.model import RemovalMode, Source
from karmel.core.planning import plan_removal
from karmel.core.protected import MachineFacts
from karmel.helper.protocol import plan_from_preview

apt_b = AptBackend()
man_b = ManualInstallBackend(Path("/"), Path.home())
items = [
    next(i for i in apt_b.list_items() if i.name == "karmel-vm-bapp"),
    next(i for i in man_b.list_items() if i.name == "karmel-vm-manual"),
]
preview = plan_removal(
    {Source.APT: apt_b, Source.MANUAL: man_b}, items, RemovalMode.REMOVE,
    machine=MachineFacts(), inventory=items,
)
assert not preview.refused, preview
Path(sys.argv[1]).write_bytes(plan_from_preview(preview).to_line())
PY

run_helper
[ "$HELPER_EXIT" -eq 0 ] || fail "batch removal exited $HELPER_EXIT: $(cat "$WORK/events")"
[ "$(last_event_status)" = done ] || fail "batch removal did not report done: $(tail -n1 "$WORK/events")"
assert_absent karmel-vm-bapp
assert_absent karmel-vm-blib
[ ! -e "$OPT_DIR" ] || fail "$OPT_DIR should have been removed"

python3 - <<'PY' || fail "History does not hold one multi-item record"
import json
records = [json.loads(l) for l in open("/var/lib/karmel/history.jsonl") if l.strip()]
final = [r for r in records if r["record"] == "operation" and r["kind"] == "remove" and r["status"] == "done"]
assert final and final[-1]["source"] == "multi" and len(final[-1]["items"]) == 2, final
PY

make_reinstall_plan apt karmel-vm-bapp >/dev/null
run_helper reinstall
[ "$HELPER_EXIT" -eq 0 ] || fail "reinstall from batch exited $HELPER_EXIT: $(cat "$WORK/events")"
assert_installed karmel-vm-bapp
assert_installed karmel-vm-blib

echo "batch_removal_reinstall: ok"
