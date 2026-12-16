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
./scripts/run.sh
```

Панель слушает `0.0.0.0:8090` (нужно для PAC/WPAD/WPAD и других устройств в LAN). Открыть локально: <http://127.0.0.1:8090>, из LAN: `http://192.168.199.101:8090` или `http://proxyhub.local:8090`. Если доступ из LAN не нужен, запускайте с `--host 127.0.0.1`.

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

## Desktop-приложение

Панель можно запускать как отдельное окно без вкладок и адресной строки — через Chromium в режиме `--app` (без Electron и без root):

```bash
cd ~/src/proxyhub
./scripts/install-desktop.sh   # ярлык в меню приложений и на рабочем столе
```

После этого в меню приложений появится **ProxyHub** (и ярлык на рабочем столе). Запуск через `scripts/desktop.sh`:

- если панель ещё не запущена — поднимает её в фоне (`scripts/run.sh`);
- открывает отдельное окно Chromium со своим профилем (`~/snap/chromium/common/proxyhub-desktop`);
- при закрытии окна панель, Xray и TUN **не останавливаются**.

Если нужен полностью автономный бинарник без Chromium, это уже Electron/Tauri/pywebview — тяжелее по зависимостям; текущий вариант работает сразу на Lubuntu с уже установленным Chromium.

## PAC, WPAD и обнаружение в LAN

Прокси Xray слушает `0.0.0.0:2080` (SOCKS5) и `0.0.0.0:2081` (HTTP), поэтому им можно пользоваться с других устройств в локальной сети. В панели на вкладке **PAC** можно выбрать режим (`all` — весь трафик, `telegram` — только Telegram), увидеть готовый PAC-скрипт и скопировать URL.

- PAC: `/pac?mode=all` и `/pac?mode=telegram`
- WPAD (для автообнаружения прокси и DHCP option 252): `/wpad.dat` (режим `all`, можно `?mode=telegram`)
- Avahi/mDNS (Bonjour): панель сама публикует имя `proxyhub.local` и сервис `ProxyHub` (`_http._tcp`) с TXT-записями `path=/pac?mode=all`, `wpad=/wpad.dat`, `http=2081`, `socks=2080`. Нужен установленный и запущенный `avahi-daemon`; без него панель работает как обычно.
- Чтобы PAC/WPAD были доступны другим устройствам, панель должна слушать LAN-интерфейс:
  ```bash
  uv run uvicorn app.main:app --host 0.0.0.0 --port 8090
  ```
  После этого URL для клиентов: `http://192.168.199.101:8090/pac?mode=all` или `http://proxyhub.local:8090/pac?mode=all`.
- Для WPAD на роутере можно прописать DHCP option 252: `http://proxyhub.local:8090/wpad.dat` (если роутер поддерживает). Тогда клиенты с «Автоматически определять настройки прокси» подхватят настройки сами.

Адрес в PAC-файле можно переопределить: `host=...` в запросе (`/pac?mode=all&host=192.168.199.101`) или переменной окружения `PROXYHUB_PROXY_HOST`.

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
app/pac.py            генерация PAC-файла и определение LAN-IP
app/discovery.py      публикация proxyhub.local и сервиса ProxyHub через Avahi/mDNS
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
| `PROXYHUB_PROXY_HOST` | LAN-IP | адрес прокси в PAC-файле |
| `PROXYHUB_SINGBOX` | `bin/sing-box` | путь к sing-box для TUN |
| `PROXYHUB_TUN_SERVICE` | `proxyhub-tun` | имя systemd-сервиса TUN |
| `PROXYHUB_SOCKS_PORT` | `2080` | SOCKS5-порт |
| `PROXYHUB_HTTP_PORT` | `2081` | HTTP-порт |
| `PROXYHUB_API_PORT` | `10085` | Xray API |
| `PROXYHUB_PROBE_BASE` | `21000` | начало диапазона пробных портов |
| `PROXYHUB_WEB_PORT` | `8090` | порт панели |
| `PROXYHUB_DEMO` | `0` | синтетические данные |
