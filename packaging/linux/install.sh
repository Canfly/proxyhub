#!/usr/bin/env bash
# Установка распакованного ProxyHub (Linux): копирует в ~/.local/share/proxyhub и создаёт команду.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# скрипт может лежать и в корне архива (рядом с install.sh), и внутри ProxyHub/
if [ -f "$HERE/proxyhub" ] || [ -d "$HERE/_internal" ] || [ -d "$HERE/ProxyHub" ]; then SRC="$HERE"; else SRC="$(cd "$HERE/.." && pwd)"; fi
DEST="${PROXYHUB_INSTALL_DIR:-$HOME/.local/share/proxyhub}"
if [ "$SRC" = "$DEST" ] || [ "$(cd "$SRC" && pwd)" = "$(cd "$DEST" 2>/dev/null && pwd)" ]; then
  echo "ProxyHub уже установлен в $DEST"
else
  mkdir -p "$DEST"
  cp -a "$SRC/." "$DEST/"
fi
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/proxyhub" <<CMD
#!/usr/bin/env bash
exec "$DEST/proxyhub" "\$@"
CMD
chmod +x "$HOME/.local/bin/proxyhub"
echo "ProxyHub установлен в $DEST"
echo "Запуск: proxyhub (или $DEST/proxyhub)"
if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
  echo "Добавьте ~/.local/bin в PATH или запускайте по полному пути."
fi
