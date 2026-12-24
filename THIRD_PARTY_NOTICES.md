# Сторонние компоненты

ProxyHub не распространяет бинарники сторонних ядер: они скачиваются при
установке с официальных релизов и проверяются по SHA-256 (см. `packaging/versions.json`).

| Компонент | Лицензия | Источник |
|---|---|---|
| Xray-core 26.11.9 (Xray, geoip.dat, geosite.dat) | MPL-2.0 | <https://github.com/XTLS/Xray-core> |
| sing-box 1.14.9 | GPL-3.0-or-later | <https://github.com/SagerNet/sing-box> |
| libcronet (в сборке sing-box) | BSD-3-Clause | Chromium / Cronet |

Python-зависимости (FastAPI, uvicorn, httpx, platformdirs, psutil, zeroconf и др.)
распространяются под собственными свободными лицензиями; их тексты доступны в
соответствующих пакетах PyPI.

Сам ProxyHub распространяется под лицензией MIT (см. `LICENSE`).

## Android-приложение

Модуль `android/` использует `libbox` (sing-box 1.14.9 для Android, gomobile AAR)
под лицензией **GPL-3.0**: <https://github.com/singbox-libbox/libbox-android>
(upstream: <https://github.com/SagerNet/sing-box>). Сам Android-клиент
распространяется под GPL-3.0 (`android/LICENSE`), исходный код — в этом же
репозитории. Бинарник `libbox.aar` не хранится в git и скачивается скриптом
`scripts/fetch-libbox.sh` с проверкой SHA-256 по `packaging/android-versions.json`.
