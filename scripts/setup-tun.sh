#!/usr/bin/env bash
# Однократная настройка TUN-режима (systemd-сервис proxyhub-tun + правило sudoers).
# Запускать через sudo: sudo bash scripts/setup-tun.sh
set -euo pipefail
if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите с root: sudo bash $0" >&2
  exit 1
fi
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PY=(.venv/bin/python); [ -x .venv/bin/python ] || PY=(uv run python)
exec "${PY[@]}" -m app.cli setup-tun --elevated
