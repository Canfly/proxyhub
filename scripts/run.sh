#!/usr/bin/env bash
# Запуск панели ProxyHub с доступом из LAN (нужно для PAC/WPAD и mDNS).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
HOST="${PROXYHUB_WEB_HOST:-0.0.0.0}"
PORT="${PROXYHUB_WEB_PORT:-8090}"
mkdir -p data
( umask 077; echo $$ > data/server.pid )
if [ -x .venv/bin/uvicorn ]; then
  exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
exec uv run uvicorn app.main:app --host "$HOST" --port "$PORT"
