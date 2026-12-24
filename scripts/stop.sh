#!/usr/bin/env bash
# Останавливает панель ProxyHub, ядро Xray и TUN (обёртка над app.cli stop).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PY=(.venv/bin/python); [ -x .venv/bin/python ] || PY=(uv run python)
"${PY[@]}" -m app.cli stop
rm -f data/server.pid
