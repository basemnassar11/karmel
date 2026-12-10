#!/bin/bash
# Runs inside the fresh test VM, as root, before any scenario (see scripts/vm-test.sh).
# Gives the VM what a user's machine has: python-apt, polkit, an unprivileged user,
# and Karmel's helper and policy installed the way the dev install does.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SRC=/root/karmel

apt-get update -qq
apt-get install -y -qq python3-apt python3-gi gir1.2-glib-2.0 pkexec polkitd \
    desktop-file-utils libgtk-3-bin  # update-desktop-database and gtk-update-icon-cache

id karmel-test >/dev/null 2>&1 || useradd -m -s /bin/bash karmel-test
install -m 0644 "$SRC/tests/vm/files/49-karmel-test.rules" /etc/polkit-1/rules.d/49-karmel-test.rules
systemctl restart polkit

# The make_*plan.py scripts run as karmel-test, which cannot read /root.
install -d -m 0755 /srv/karmel-vm
install -m 0644 "$SRC/tests/vm/make_plan.py" /srv/karmel-vm/make_plan.py
install -m 0644 "$SRC/tests/vm/make_snap_plan.py" /srv/karmel-vm/make_snap_plan.py
install -m 0644 "$SRC/tests/vm/make_repair_plan.py" /srv/karmel-vm/make_repair_plan.py
install -m 0644 "$SRC/tests/vm/make_file_plan.py" /srv/karmel-vm/make_file_plan.py

"$SRC/scripts/dev-install-helper.sh"
echo "provisioned: $(lsb_release -ds)"
