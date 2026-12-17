#!/usr/bin/env bash
# Однократная настройка TUN-режима для ProxyHub (запускать через sudo):
#   sudo bash scripts/setup-tun.sh
#
# Устанавливает systemd-сервис proxyhub-tun (sing-box в режиме TUN)
# и правило sudoers, чтобы кнопки в панели могли включать/выключать его без пароля.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите с root: sudo bash $0" >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-}"
if [ -z "$RUN_USER" ] || [ "$RUN_USER" = "root" ]; then
  RUN_USER="$(stat -c '%U' "$PROJECT_DIR")"
fi
USER_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
UNIT_PATH="/etc/systemd/system/proxyhub-tun.service"
SUDOERS_PATH="/etc/sudoers.d/proxyhub-tun"
SYSTEMCTL="$(command -v systemctl)"
SINGBOX_BIN="$PROJECT_DIR/bin/sing-box"
TUN_CONFIG="$PROJECT_DIR/data/tun.json"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"

if [ "$RUN_USER" = "root" ] || [ -z "$USER_HOME" ]; then
  echo "Не удалось определить пользователя проекта (запустите через sudo от обычного пользователя)" >&2
  exit 1
fi

if [ ! -x "$SINGBOX_BIN" ]; then
  echo "Не найден $SINGBOX_BIN — положите sing-box в bin/." >&2
  exit 1
fi

echo "Проект: $PROJECT_DIR"
echo "Пользователь панели: $RUN_USER"
echo "systemctl: $SYSTEMCTL"

# Начальный конфиг TUN, чтобы сервис можно было проверить сразу
if [ ! -f "$TUN_CONFIG" ]; then
  if [ ! -x "$PYTHON_BIN" ]; then
    echo "Не найден $PYTHON_BIN — сначала выполните 'uv sync' в каталоге проекта." >&2
    exit 1
  fi
  mkdir -p "$PROJECT_DIR/data"
  chown "$RUN_USER":"$RUN_USER" "$PROJECT_DIR/data" 2>/dev/null || true
  sudo -u "$RUN_USER" env -C "$PROJECT_DIR" "$PYTHON_BIN" -c "from app.tun import write_config; write_config()"
fi

cat > "$UNIT_PATH" <<EOF
[Unit]
Description=ProxyHub TUN (sing-box -> Xray SOCKS)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
ExecStart=$SINGBOX_BIN --disable-color run -c $TUN_CONFIG
Restart=on-failure
RestartSec=3
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 "$UNIT_PATH"

cat > "$SUDOERS_PATH" <<EOF
$RUN_USER ALL=(root) NOPASSWD: $SYSTEMCTL start proxyhub-tun, $SYSTEMCTL stop proxyhub-tun, $SYSTEMCTL restart proxyhub-tun
EOF
chmod 0440 "$SUDOERS_PATH"
if command -v visudo >/dev/null 2>&1; then
  if ! visudo -cf "$SUDOERS_PATH" >/dev/null; then
    rm -f "$SUDOERS_PATH"
    echo "Ошибка проверки sudoers, файл удалён." >&2
    exit 1
  fi
fi

"$SYSTEMCTL" daemon-reload

echo
echo "Готово. Установлено:"
echo "  $UNIT_PATH"
echo "  $SUDOERS_PATH"
echo
echo "Теперь TUN можно включать и выключать кнопками в панели ProxyHub."
echo "Проверка вручную:  sudo systemctl start proxyhub-tun   (ядро панели должно быть запущено)"
