#!/usr/bin/env bash
# Устанавливает systemd user-сервис ProxyHub (автозапуск панели при входе в систему).
# Запускать без root: ./scripts/install-autostart.sh
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/proxyhub.service"
mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<UNIT_EOF
[Unit]
Description=ProxyHub panel
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/scripts/run.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT_EOF
systemctl --user daemon-reload
systemctl --user enable proxyhub.service
echo "Установлен и включён user-сервис: $UNIT"
