# Repository Guidelines

## Project Structure & Module Organization

- `app/main.py` defines the FastAPI routes, application lifecycle, and background tasks. `app/config.py` owns environment settings and paths; `app/db.py` handles SQLite persistence.
- `app/subscriptions.py` parses subscriptions, `app/core.py` manages Xray, and `app/collector.py` collects metrics. `app/tun.py`, `app/pac.py`, and `app/discovery.py` handle TUN, PAC/WPAD, and mDNS respectively.
- `static/` contains the browser UI and icon, `docs/` holds screenshots, `scripts/` contains Linux launch and setup scripts, and `tests/` contains the unit suite.

## Build, Test, and Development Commands

Run these from the repository root. Use Python 3.11 or newer; the frontend has no separate build step.

- `uv sync` installs dependencies into `.venv` using `uv.lock`.
- `PROXYHUB_DEMO=1 uv run uvicorn app.main:app --host 127.0.0.1 --port 8090` runs the panel locally with synthetic data and no proxy core.
- `PROXYHUB_WEB_HOST=127.0.0.1 ./scripts/run.sh` starts the regular panel on loopback. Without the host override, the launcher listens on all interfaces.
- `uv run unittest discover -s tests -v` runs the full test suite.

## Coding Style & Naming Conventions

Use four spaces and `snake_case` for Python functions and variables, and `PascalCase` for classes. Use two spaces and `camelCase` for JavaScript, matching `static/app.js`. Keep new UI copy in Russian. No formatter or linter is configured; match the surrounding code.

## Testing Guidelines

Use standard-library `unittest`, with `test_*.py` files and `test_*` methods. Add regression cases alongside related tests in `tests/test_unit.py` or `tests/test_autoswitch.py`. Mock network and process dependencies so the suite can run without proxy binaries or root access. No numeric coverage target is configured.

## Commit & Pull Request Guidelines

Follow the history: use a descriptive Russian subject that names the affected behavior, without a required prefix. In pull requests, explain what changed and how it was verified, link related issues when available, and include screenshots for visible UI changes.

## Security & Local Configuration

Keep subscription tokens, HWIDs, and runtime data out of commits and screenshots. `data/` and `bin/` are Git-ignored. Prefer loopback for development and do not expose unauthenticated proxy ports to the internet.
