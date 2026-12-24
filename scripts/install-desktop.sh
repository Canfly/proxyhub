#!/usr/bin/env bash
# Устанавливает ярлык ProxyHub в меню приложений и на рабочий стол (без root).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PY=(.venv/bin/python); [ -x .venv/bin/python ] || PY=(uv run python)
exec "${PY[@]}" -m app.cli shortcuts
