#!/usr/bin/env bash
# Скачивает libbox.aar (sing-box для Android) по закреплённой в packaging/android-versions.json
# версии и проверяет SHA-256. Результат: android/app/libs/libbox.aar (в .gitignore).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

read -r URL SHA DEST < <(python3 - <<'PY'
import json
data = json.load(open("packaging/android-versions.json", encoding="utf-8"))["libbox"]
print(data["url"], data["sha256"], data["dest"])
PY
)

mkdir -p "$(dirname "$DEST")"
if [ -f "$DEST" ] && echo "$SHA  $DEST" | sha256sum -c - >/dev/null 2>&1; then
  echo "libbox.aar уже скачан и совпадает по SHA-256"
  exit 0
fi

TMP="$DEST.tmp"
echo "Скачиваем libbox.aar: $URL"
curl -fsSL --retry 3 --retry-delay 2 -o "$TMP" "$URL"
echo "$SHA  $TMP" | sha256sum -c -
mv "$TMP" "$DEST"
echo "Готово: $DEST"
