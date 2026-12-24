# Repository Guidelines

## Project Structure & Module Organization

- `app/main.py` defines the FastAPI routes, application lifecycle, and background tasks. `app/config.py` owns environment settings and paths; `app/db.py` handles SQLite persistence. `app/cli.py` is the single entry point, `app/bootstrap.py` downloads/verifies cores, `app/installation.py` handles TUN/shortcuts/diagnostics, `app/platform/` holds OS-specific process, network, security and shell helpers, and `app/tun_linux.py` / `app/tun_windows.py` are the TUN backends.
- `app/subscriptions.py` parses subscriptions, `app/core.py` manages Xray, and `app/collector.py` collects metrics. `app/tun.py`, `app/pac.py`, and `app/discovery.py` handle TUN, PAC/WPAD, and mDNS respectively.
- `static/` contains the browser UI and icon, `docs/` holds screenshots and `docs/android.md`, `scripts/` contains thin Linux dev wrappers and `fetch-libbox.sh`, `packaging/` holds the core manifests (`versions.json`, `android-versions.json`), PyInstaller spec, installers and the Inno Setup script, `android/` is the native Android VPN client (Kotlin + Compose + libbox), and `tests/` contains the desktop unit suite.

## Build, Test, and Development Commands

Run these from the repository root. Use Python 3.11 or newer; the frontend has no separate build step.

- `uv sync` installs dependencies into `.venv` using `uv.lock`.
- `PROXYHUB_DEMO=1 uv run uvicorn app.main:app --host 127.0.0.1 --port 8090` runs the panel locally with synthetic data and no proxy core.
- `uv run python -m app.cli run --no-open` starts the regular panel on loopback. `--host 0.0.0.0` (or `PROXYHUB_WEB_HOST=0.0.0.0`) opens it to LAN and requires a panel password.
- `uv run python -m app.cli install` / `install-cores` / `doctor` / `stop` / `setup-tun` manage cores (downloaded from `packaging/versions.json` with SHA-256), TUN and diagnostics; the same CLI runs frozen builds (`ProxyHub/proxyhub`).
- `uv run unittest discover -s tests -v` runs the full desktop test suite.
- `./scripts/fetch-libbox.sh` downloads the pinned libbox AAR for Android (into `android/app/libs/`, git-ignored).
- `cd android && ./gradlew :app:testDebugUnitTest :app:assembleDebug --no-daemon` runs Android unit tests and builds debug APKs (requires JDK 17 and Android SDK with platform 35 / build-tools 35.0.0).

## Coding Style & Naming Conventions

Use four spaces and `snake_case` for Python functions and variables, and `PascalCase` for classes. Use two spaces and `camelCase` for JavaScript, matching `static/app.js`. Keep new UI copy in Russian. No formatter or linter is configured; match the surrounding code.

## Testing Guidelines

Use standard-library `unittest`, with `test_*.py` files and `test_*` methods. Add regression cases alongside related tests in `tests/test_unit.py` or `tests/test_autoswitch.py`. Mock network and process dependencies so the suite can run without proxy binaries or root access. No numeric coverage target is configured.

## Commit & Pull Request Guidelines

Follow the history: use a descriptive Russian subject that names the affected behavior, without a required prefix. In pull requests, explain what changed and how it was verified, link related issues when available, and include screenshots for visible UI changes.

## Security & Local Configuration

Keep subscription tokens, HWIDs, and runtime data out of commits and screenshots. `data/` and `bin/` are Git-ignored. Prefer loopback for development and do not expose unauthenticated proxy ports to the internet.
