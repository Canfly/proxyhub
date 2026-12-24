#!/usr/bin/env bash
set -euo pipefail
DEST="${PROXYHUB_INSTALL_DIR:-$HOME/.local/share/proxyhub}"
"$DEST/proxyhub" uninstall || true
rm -f "$HOME/.local/bin/proxyhub"
rm -rf "$DEST"
echo "ProxyHub удалён."
