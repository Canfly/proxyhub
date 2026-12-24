# ProxyHub для Android

Отдельный нативный VPN-клиент в каталоге `android/` (Kotlin + Jetpack Compose).
Он не запускает Python-бэкенд и бинарники ядра как процессы: системный VPN
создаётся через `VpnService`, а `sing-box` работает внутри процесса приложения
как библиотека `libbox` (gomobile AAR).

## Что умеет

- Подписки: Xray JSON-конфиги (включая VLESS + Reality/XHTTP для парсинга),
  base64-списки и ссылки `vmess://`, `vless://`, `trojan://`, `ss://`; заголовки
  Happ (`User-Agent: Happ/2.0`, `x-hwid`, `x-device-os`, `x-device-ver` и др.).
- Список узлов: поиск, сортировка по названию/задержке, избранное, проверка
  задержки через `https://www.gstatic.com/generate_204` (204 за ≤5 с).
- Подключение VPN по кнопке, выбор узла на ходу (через selector-outbound без
  перезапуска сервиса), авторезерв: 2 сбоя подряд → проверка резерва → лучший
  живой узел.
- Экран «Подключение» со скоростью (uplink/downlink из libbox), логи ядра и
  приложения с фильтром/паузой/копированием, настройки (HWID, версия ядра).
- Уведомление foreground-сервиса со статусом и кнопкой «Отключить».

## Ограничения

- **XHTTP не поддерживается** ядром sing-box 1.14 (официальный upstream). Узлы с
  `type=xhttp`/`splithttp` разбираются и видны в списке с пометкой «не
  поддерживается», но в конфиг не попадают. Для XHTTP нужен форк ядра
  (например, с тегом `with_xhttp`) или отдельная интеграция `libXray` +
  `tun2socks`. Reality, Vision, WS, gRPC, HTTP/2, HTTPUpgrade, Shadowsocks,
  VMess, Trojan поддерживаются.
- Android 7.0+ (minSdk 24), собрано под API 35. Требуется реальное arm64-устройство
  для проверки VPN (x86_64-эмулятор может не подойти для arm64-only сборки, но
  universal APK содержит и x86_64).
- Нет PAC/WPAD/mDNS/карты сервисов — на телефоне они не нужны.
- Подпись release-APK: без секретов GitHub Actions собирается debug-APK
  (подписан debug-ключом, устанавливается, но не для Play/F-Droid).

## Сборка

Требования: JDK 17, Android SDK (platform 35, build-tools 35.0.0), Python 3
для скрипта загрузки ядра.

```bash
# 1. Скачать libbox.aar (119 МБ, в .gitignore) и проверить SHA-256
./scripts/fetch-libbox.sh

# 2. Тесты и debug APK
cd android
./gradlew :app:testDebugUnitTest :app:assembleDebug --no-daemon

# 3. APK
ls app/build/outputs/apk/debug/
# app-arm64-v8a-debug.apk (≈40 МБ) и app-universal-debug.apk (≈140 МБ)
```

`ANDROID_HOME` должен указывать на Android SDK. Ядро можно обновить, изменив
версию/URL/SHA-256 в `packaging/android-versions.json`.

## Почему Android предупреждает и как подписать

- Предупреждения «установка из неизвестного источника» / Play Protect появляются у любого
  APK, установленного не из Google Play, — подписью это не убирается полностью. Для
  распространения нужен Google Play (с декларацией VpnService), RuStore или F-Droid.
- Debug-ключ (`android/debug.keystore`) лежит в репозитории и одинаков у всех: он годится
  только для тестов и обновлений поверх debug-сборок. Для публикации сделайте свой release-ключ.
- После перехода с debug-ключа на release-ключ приложение один раз нужно переустановить
  (подписи не совпадают, данные при удалении старой версии теряются).

```bash
keytool -genkeypair -v -keystore proxyhub-release.jks -alias proxyhub \
  -keyalg RSA -keysize 4096 -validity 10000
base64 -w0 proxyhub-release.jks > proxyhub-release.b64   # для GitHub Secrets
```

Локальная сборка: создайте `android/keystore.properties` (в `.gitignore`):

```properties
storeFile=/путь/к/proxyhub-release.jks
storePassword=...
keyAlias=proxyhub
keyPassword=...
```

и выполните `cd android && ./gradlew :app:assembleRelease` — APK появится в
`app/build/outputs/apk/release/app-arm64-v8a-release.apk`. Проверка подписи:
`apksigner verify --print-certs app-arm64-v8a-release.apk`.

Для CI (`Canfly/proxyhub`, workflow `release.yml` на тег `v*`):

```bash
gh secret set ANDROID_KEYSTORE_B64 -R Canfly/proxyhub < proxyhub-release.b64
gh secret set ANDROID_KEYSTORE_PASSWORD -R Canfly/proxyhub
gh secret set ANDROID_KEY_ALIAS -R Canfly/proxyhub          # например: proxyhub
gh secret set ANDROID_KEY_PASSWORD -R Canfly/proxyhub
```

Пока секретов нет, workflow собирает debug-подписанные APK (их можно ставить и
обновлять, но Play Protect относится к ним как к отладочным).

## Подпись release-APK

`android/app/build.gradle.kts` читает параметры подписи из env-переменных или
файла `android/keystore.properties` (в `.gitignore`):

```properties
storeFile=/path/to/release.keystore
storePassword=...
keyAlias=...
keyPassword=...
```

Или переменные `ANDROID_KEYSTORE_PATH`, `ANDROID_KEYSTORE_PASSWORD`,
`ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`.

Для GitHub Actions добавьте secrets репозитория `Canfly/proxyhub`:
`ANDROID_KEYSTORE_B64` (base64 от `.jks`), `ANDROID_KEYSTORE_PASSWORD`,
`ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`. Workflow `release.yml` на тег `v*`
соберёт `ProxyHub-Android-<версия>-arm64-v8a.apk`, `-universal.apk` и
`SHA256SUMS` и приложит их к черновику релиза.

## CI

- `.github/workflows/android.yml` — на push/PR по `android/**`: юнит-тесты и
  debug-APK.
- `.github/workflows/release.yml` — job `android` в релизном конвейере.

## Как это устроено

```
android/app/src/main/java/com/canfly/proxyhub/
  subs/SubscriptionParser.kt   порт app/subscriptions.py (Xray JSON, URI, base64, Happ)
  subs/SubscriptionFetcher.kt  загрузка с заголовками Happ
  core/ConfigBuilder.kt        Xray outbound -> sing-box JSON, selector, probe-порты
  core/VpnState.kt             состояние для UI: статус, трафик, логи, задержки
  storage/                     Room (subs, nodes, latency, events), Prefs (HWID, выбор)
  monitor/Probe.kt             проверка через локальный SOCKS (gstatic/204)
  monitor/AutoSwitch.kt        порог сбоев и выбор лучшего резерва
  monitor/HealthMonitor.kt     цикл проверки выбранного узла и авторезерва
  vpn/VpnPlatform.kt           PlatformInterface libbox: openTun, protect, интерфейсы
  vpn/ProxyVpnService.kt       VpnService + CommandServer/CommandClient + уведомление
  ui/                          Compose: Подключение, Узлы, Подписки, Логи, Настройки
```

Поток: `VpnService.prepare` → `ProxyVpnService` (foreground, тип `specialUse`) →
`Libbox.setup` → `CommandServer` → `startOrReloadService(configJson)` → libbox
вызывает `openTun(TunOptions)` → `VpnService.Builder.establish()` → fd.
`CommandClient` в том же процессе отдаёт статус/трафик/логи; профили узлов
проверяются через отдельные `probe-i` SOCKS-порты (как на десктопе).

## Лицензия

Android-приложение распространяется под **GPL-3.0** (`android/LICENSE`),
поскольку `libbox`/sing-box распространяется под GPL-3.0. Исходный код
доступен в этом же репозитории. Десктопная часть остаётся под MIT; см.
`THIRD_PARTY_NOTICES.md`.
