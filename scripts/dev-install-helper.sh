#!/bin/bash
# Development install of the privileged helper and its polkit policy.
# Run it yourself, as root:  sudo scripts/dev-install-helper.sh [--uninstall]
#
# polkit runs the helper as root, so it must never be a file you can write to.
# This copies the helper and the karmel package to root-owned locations instead of
# pointing polkit at this checkout. Re-run it after changing helper code.
# The .deb installs the same files to the same paths; use one or the other. The VM tests use this
# script, except deb_install.sh, which swaps it for the .deb and back.
set -euo pipefail

POLICY=/usr/share/polkit-1/actions/io.github.basemnassar11.Karmel.policy
HELPER=/usr/libexec/karmel/karmel-helper
LIB=/usr/lib/karmel

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this as root: sudo $0 $*" >&2
    exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
    rm -rf "$LIB" /usr/libexec/karmel
    rm -f "$POLICY"
    echo "Removed the Karmel helper and its polkit policy."
    exit 0
fi

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

install -d -m 0755 -o root -g root "$LIB" /usr/libexec/karmel
rm -rf "$LIB/karmel"
cp -r --no-preserve=ownership "$SRC/karmel" "$LIB/karmel"
find "$LIB/karmel" -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root "$LIB/karmel"
chmod -R go-w,a+rX "$LIB/karmel"
install -m 0755 -o root -g root "$SRC/data/karmel-helper" "$HELPER"
install -m 0644 -o root -g root "$SRC/data/polkit/io.github.basemnassar11.Karmel.policy" "$POLICY"

echo "Installed $HELPER and $POLICY."
echo "Karmel will now ask for an administrator password before each removal."
