#!/usr/bin/env bash
# Устанавливает ярлык ProxyHub в меню приложений и на рабочий стол (без root).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="$HOME/.local/share/applications"
mkdir -p "$APP_DIR"

cat > "$APP_DIR/proxyhub.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=ProxyHub
Comment=Локальный прокси-клиент и панель управления
Exec=$PROJECT_DIR/scripts/desktop.sh
Icon=$PROJECT_DIR/static/icon.svg
Terminal=false
Categories=Network;
StartupWMClass=ProxyHub
EOF
chmod 0644 "$APP_DIR/proxyhub.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

if [ -d "$HOME/Desktop" ]; then
  cp "$APP_DIR/proxyhub.desktop" "$HOME/Desktop/proxyhub.desktop"
  chmod +x "$HOME/Desktop/proxyhub.desktop"
  if command -v gio >/dev/null 2>&1; then
    gio set "$HOME/Desktop/proxyhub.desktop" metadata::trusted true >/dev/null 2>&1 || true
  fi
fi

echo "Ярлык установлен:"
echo "  $APP_DIR/proxyhub.desktop"
if [ -d "$HOME/Desktop" ]; then
  echo "  $HOME/Desktop/proxyhub.desktop"
fi
echo "Запуск из меню приложений: ProxyHub"
