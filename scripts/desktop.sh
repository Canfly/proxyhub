#!/usr/bin/env bash
# Запуск ProxyHub как отдельного окна (Chromium/Chrome --app или браузер).
# При закрытии окна останавливает панель, ядро Xray и TUN (--stop-on-close).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PY=(.venv/bin/python); [ -x .venv/bin/python ] || PY=(uv run python)
exec "${PY[@]}" -m app.cli run --stop-on-close
