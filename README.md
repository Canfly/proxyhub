# ProxyHub

Локальный клиент и панель для прокси-подписок: ядро **Xray-core**, сбор логов и метрик, история в SQLite, веб-интерфейс в браузере.

## Что умеет

- Подписки: JSON-конфиги Xray (в том числе VLESS + XHTTP, как у OpenGate/Happ) и base64-списки `vmess://`, `vless://`, `trojan://`, `ss://`
- Запрос подписки с заголовками Happ (`User-Agent: Happ/2.0`, `x-hwid` и др.); HWID сохраняется в `data/hwid`
- Запуск/остановка ядра, выбор узла (переключение — перезапуск ядра с новым маршрутом)
- SOCKS5 на `127.0.0.1:2080` и HTTP-прокси на `127.0.0.1:2081`, без root
- Логи ядра с фильтром по уровню
- Соединения из access-лога Xray: назначение, узел, входящий порт, статус
- График скорости (из Xray StatsService, только пользовательский трафик)
- Замер задержки до каждого узла раз в 30 секунд через отдельные пробные SOCKS-входы (параллельно)
- TUN-режим (весь трафик системы): «весь трафик через VPN» или «только Telegram»

## Запуск

```bash
cd ~/src/proxyhub
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8090
```

Открыть: <http://127.0.0.1:8090>

Демо-режим без ядра:

```bash
PROXYHUB_DEMO=1 uv run uvicorn app.main:app --host 127.0.0.1 --port 8090
```

## Ядро

В `bin/` лежит Xray-core 26.11.9 (`xray`, `geoip.dat`, `geosite.dat`). Путь можно переопределить через `PROXYHUB_CORE` и `XRAY_LOCATION_ASSET`.

Проверка, что прокси работает:

```bash
curl -x socks5h://127.0.0.1:2080 https://api.telegram.org
```

## TUN-режим (весь трафик системы)

Xray не умеет TUN, поэтому TUN-вход делает `bin/sing-box` (1.14.9), а трафик он передаёт в Xray через SOCKS `127.0.0.1:2080`. Создание TUN-интерфейса требует root, поэтому один раз выполните:

```bash
cd ~/src/proxyhub
sudo bash scripts/setup-tun.sh
```

Скрипт ставит systemd-сервис `proxyhub-tun` и правило sudoers, чтобы кнопки в панели могли запускать/останавливать его без пароля. После этого в панели на вкладке «Обзор» появляются кнопки:

- **Весь трафик через VPN** — весь трафик системы идёт через выбранный узел;
- **Только Telegram** — через VPN идут домены и IP Telegram, остальное напрямую;
- **Выключить TUN** — вернуть обычную сеть.

Перед включением TUN ядро Xray должно быть запущено. При остановке ядра или панели TUN выключается автоматически, чтобы не оставить систему без сети. Журнал сервиса:

```bash
journalctl -u proxyhub-tun -f
```

Если TUN включён, переключение узла в панели кратковременно прерывает соединения (Xray перезапускается с новым маршрутом) и затем трафик продолжает идти через новый узел.

## Как это устроено

```
app/config.py         пути, порты, переменные окружения
app/db.py             SQLite: подписки, узлы, трафик, задержки, соединения, логи
app/subscriptions.py  загрузка подписки с заголовками Happ и разбор в outbound Xray
app/core.py           генерация конфига Xray, запуск ядра, чтение логов
app/collector.py      фоновые циклы: трафик (StatsService), соединения (access.log), задержки (пробные порты)
app/tun.py            генерация конфига sing-box для TUN и управление сервисом proxyhub-tun
app/main.py           FastAPI: REST API и раздача панели
static/               интерфейс: index.html, app.js, style.css
scripts/setup-tun.sh  однократная настройка TUN (systemd + sudoers, нужен root)
bin/                  Xray, sing-box, geo-базы
```

Данные лежат в `data/proxyhub.db`, конфиг ядра — в `data/xray.json`, конфиг TUN — в `data/tun.json`, access-лог — в `data/access.log`, HWID — в `data/hwid`.

Внутренние порты: `2080` SOCKS, `2081` HTTP, `10085` Xray API (StatsService), `21000+` пробные SOCKS-порты по одному на узел.

## Ограничения

- Соединения закрываются по таймауту 120 секунд: Xray не пишет в access-лог момент закрытия, а per-connection трафик недоступен — только суммарный по входящим портам.
- Провайдер может ограничивать, какие сайты идут через его узлы (зависит от подписки/профиля).
- TUN-режим требует однократной настройки через `sudo bash scripts/setup-tun.sh` (root).

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `PROXYHUB_CORE` | `bin/xray` | путь к бинарнику ядра |
| `PROXYHUB_SINGBOX` | `bin/sing-box` | путь к sing-box для TUN |
| `PROXYHUB_TUN_SERVICE` | `proxyhub-tun` | имя systemd-сервиса TUN |
| `PROXYHUB_SOCKS_PORT` | `2080` | SOCKS5-порт |
| `PROXYHUB_HTTP_PORT` | `2081` | HTTP-порт |
| `PROXYHUB_API_PORT` | `10085` | Xray API |
| `PROXYHUB_PROBE_BASE` | `21000` | начало диапазона пробных портов |
| `PROXYHUB_WEB_PORT` | `8090` | порт панели |
| `PROXYHUB_DEMO` | `0` | синтетические данные |
