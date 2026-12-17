#!/usr/bin/env bash
# Запуск ProxyHub как отдельного окна (desktop-приложение на базе Chromium).
# При закрытии окна останавливает панель, ядро Xray и TUN.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

PORT="${PROXYHUB_WEB_PORT:-8090}"
URL="http://127.0.0.1:${PORT}/"

# 1. Если панель ещё не запущена — поднять её в фоне (не трогая уже работающую).
if ! curl -fsS --max-time 2 "${URL}api/state" >/dev/null 2>&1; then
  if command -v socat >/dev/null 2>&1; then
    pkill -f "socat TCP-LISTEN:${PORT}" 2>/dev/null || true
  fi
  mkdir -p data
  setsid nohup ./scripts/run.sh >> data/server.log 2>&1 < /dev/null &
  for _ in $(seq 1 40); do
    sleep 0.25
    if curl -fsS --max-time 1 "${URL}api/state" >/dev/null 2>&1; then
      break
    fi
  done
fi

CHROME="$(command -v chromium || command -v chromium-browser || true)"
if [ -z "$CHROME" ]; then
  echo "Не найден Chromium. Установите chromium или запустите панель в браузере: ${URL}" >&2
  exit 1
fi

# Snap-версия Chromium имеет доступ только к ~/snap/chromium/...,
# обычная — к ~/.local/share/...
case "$CHROME" in
  /snap/*)
    PROFILE="$HOME/snap/chromium/common/proxyhub-desktop"
    ;;
  *)
    PROFILE="${XDG_DATA_HOME:-$HOME/.local/share}/proxyhub/chromium"
    ;;
esac
mkdir -p "$PROFILE"

ARGS=(
  "--app=${URL}"
  "--class=ProxyHub"
  "--window-size=1280,920"
  "--user-data-dir=${PROFILE}"
  "--no-first-run"
  "--no-default-browser-check"
  "--password-store=basic"
)

if [ "${PROXYHUB_DESKTOP_DRY_RUN:-0}" = "1" ]; then
  printf '%s\n' "$CHROME" "${ARGS[@]}"
  exit 0
fi

CLEANED=0
cleanup() {
  if [ "$CLEANED" = "0" ]; then
    CLEANED=1
    "$PROJECT_DIR/scripts/stop.sh" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

"$CHROME" "${ARGS[@]}"
