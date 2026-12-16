#!/usr/bin/env bash
# Запуск панели ProxyHub с доступом из LAN (нужно для PAC/WPAD и mDNS).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
exec uv run uvicorn app.main:app --host "${PROXYHUB_WEB_HOST:-0.0.0.0}" --port "${PROXYHUB_WEB_PORT:-8090}"
