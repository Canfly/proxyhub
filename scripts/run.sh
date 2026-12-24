#!/usr/bin/env bash
# Запуск панели ProxyHub (обёртка над app.cli для разработки; приложение использует `proxyhub`).
# Доступ из LAN: PROXYHUB_WEB_HOST=0.0.0.0 (нужен PROXYHUB_PASSWORD).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PROXYHUB_WEB_HOST="${PROXYHUB_WEB_HOST:-127.0.0.1}"
export PROXYHUB_WEB_PORT="${PROXYHUB_WEB_PORT:-8090}"
mkdir -p data
( umask 077; echo $$ > data/server.pid )
PY=(.venv/bin/python); [ -x .venv/bin/python ] || PY=(uv run python)
exec "${PY[@]}" -m app.cli serve
