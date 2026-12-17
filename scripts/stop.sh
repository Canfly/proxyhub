#!/usr/bin/env bash
# Останавливает панель ProxyHub, ядро Xray и TUN (sing-box).
set -uo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

is_our_panel() {
  local pid="${1:-}"
  [ -n "$pid" ] || return 1
  [ -r "/proc/$pid/cmdline" ] || return 1
  local cmd
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  case "$cmd" in
    *uvicorn*app.main:app*) ;;
    *) return 1 ;;
  esac
  [ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)" = "$PROJECT_DIR" ]
}

stop_panel() {
  if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet proxyhub.service 2>/dev/null; then
    systemctl --user stop proxyhub.service >/dev/null 2>&1 || true
  fi

  local pids=()
  if [ -f data/server.pid ]; then
    local pid
    pid="$(cat data/server.pid 2>/dev/null || true)"
    if is_our_panel "$pid"; then pids+=("$pid"); fi
    rm -f data/server.pid
  fi
  if command -v pgrep >/dev/null 2>&1; then
    local pid
    while read -r pid; do
      [ -n "$pid" ] || continue
      if is_our_panel "$pid"; then pids+=("$pid"); fi
    done < <(pgrep -f "uvicorn[[:space:]]+app\.main:app" 2>/dev/null || true)
  fi

  if [ "${#pids[@]}" -eq 0 ]; then
    return 0
  fi
  kill -TERM "${pids[@]}" 2>/dev/null || true
  local i alive pid
  for i in $(seq 1 50); do
    alive=0
    for pid in "${pids[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then alive=1; fi
    done
    [ "$alive" = 0 ] && break
    sleep 0.1
  done
  for pid in "${pids[@]}"; do
    kill -KILL "$pid" 2>/dev/null || true
  done
}

stop_backend() {
  local py
  if [ -x .venv/bin/python ]; then
    py=(.venv/bin/python)
  else
    py=(uv run python)
  fi
  "${py[@]}" - <<'PY' 2>/dev/null || true
import asyncio
import sys

from app import core, db, tun


async def main() -> None:
    db.init()
    db.set_setting("core_wanted", "0")
    db.set_setting("tun_wanted", "0")
    if tun.is_installed():
        try:
            await tun.stop(quiet=True)
        except Exception as exc:
            print(f"не удалось остановить TUN: {exc}", file=sys.stderr)
    c = core.Core()
    try:
        await c.adopt()
    except Exception:
        pass
    try:
        await c.stop()
    except Exception as exc:
        print(f"не удалось остановить xray: {exc}", file=sys.stderr)


asyncio.run(main())
PY
}

stop_panel
stop_backend
rm -f data/server.pid
