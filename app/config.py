import json
import os
import sys
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from platformdirs import user_config_dir, user_data_dir

APP_NAME = "ProxyHub"
DEMO = os.environ.get("PROXYHUB_DEMO", "0") == "1"
FROZEN = bool(getattr(sys, "frozen", False))


def _bundle_root() -> Path:
    """Каталог, откуда берутся static/, packaging/ и встроенные ядра."""
    if FROZEN:
        # в onedir-сборке _MEIPASS указывает на _internal, а exe лежит уровнем выше
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


ROOT = _bundle_root()


def _resolve_dir(kind: str) -> Path:
    """Каталог данных: явный env, portable-режим или платформенный каталог пользователя.

    В исходной копии (не frozen, не demo, не задан PROXYHUB_DATA_DIR) данные,
    как и раньше, лежат в ./data — удобно для разработки.
    """
    if os.environ.get("PROXYHUB_DATA_DIR"):
        return Path(os.environ["PROXYHUB_DATA_DIR"]).expanduser()
    if FROZEN or os.environ.get("PROXYHUB_PORTABLE", "0") == "1":
        portable = ROOT / "data"
        if FROZEN and (Path(sys.executable).resolve().parent / "portable.txt").exists():
            return portable
        if FROZEN:
            return Path(user_data_dir(APP_NAME, appauthor=False)) if kind == "data" else Path(user_config_dir(APP_NAME, appauthor=False))
        return portable
    return ROOT / "data" if kind == "data" else ROOT / "config"


DEMO_DATA = DEMO and not os.environ.get("PROXYHUB_DATA_DIR")
_demo_dir = TemporaryDirectory(prefix="proxyhub-demo-") if DEMO_DATA else None
if _demo_dir:
    DATA_DIR = CONFIG_DIR = Path(_demo_dir.name)
else:
    if os.environ.get("PROXYHUB_DATA_DIR"):
        DATA_DIR = Path(os.environ["PROXYHUB_DATA_DIR"]).expanduser()
    else:
        DATA_DIR = _resolve_dir("data")
    if os.environ.get("PROXYHUB_CONFIG_DIR"):
        CONFIG_DIR = Path(os.environ["PROXYHUB_CONFIG_DIR"]).expanduser()
    elif os.environ.get("PROXYHUB_DATA_DIR"):
        CONFIG_DIR = DATA_DIR
    else:
        CONFIG_DIR = _resolve_dir("config")
STATIC_DIR = ROOT / "static"
PACKAGING_DIR = ROOT / "packaging"
BIN_DIR = ROOT / "bin"


def _load_config_file() -> dict:
    """Необязательный файл конфигурации config.json в каталоге конфигурации."""
    names = ["config.json", "proxyhub.json"]
    folders = [Path(os.environ["PROXYHUB_CONFIG"])] if os.environ.get("PROXYHUB_CONFIG") else [CONFIG_DIR]
    for folder in folders:
        for name in names:
            path = folder / name
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
    return {}


_CONFIG = _load_config_file()


def _setting(name: str, default, key: str | None = None, cast=None):
    """Значение из env → файл конфигурации → значение по умолчанию."""
    env = os.environ.get(name)
    if env is not None and env != "":
        return cast(env) if cast else env
    value = _CONFIG.get(key or name.lower())
    if value is not None:
        return cast(value) if cast else value
    return default


def _cores_dir_default() -> str:
    env = os.environ.get("PROXYHUB_CORES_DIR")
    if env:
        return str(Path(env).expanduser())
    if FROZEN:
        path = DATA_DIR / "cores"
        path.mkdir(parents=True, exist_ok=True)
        return str(path)
    return str(BIN_DIR)


def _bin(name: str, env_name: str, sub: str = "") -> str:
    if os.environ.get(env_name):
        return os.environ[env_name]
    base = Path(_cores_dir_default())
    suffix = ".exe" if os.name == "nt" and not name.lower().endswith(".exe") else ""
    configured = _CONFIG.get(env_name)
    if configured and os.path.exists(configured):
        return configured
    candidate = base / sub / (name + suffix)
    if candidate.exists():
        return str(candidate)
    legacy = BIN_DIR / (name + suffix)
    if legacy.exists():
        return str(legacy)
    return str(candidate)


DB_PATH = DATA_DIR / "proxyhub.db"
CORE_CONFIG = DATA_DIR / "xray.json"
CORE_LOG = DATA_DIR / "xray.log"
CORE_PID = DATA_DIR / "xray.pid"
ACCESS_LOG = DATA_DIR / "access.log"
HWID_FILE = DATA_DIR / "hwid"

CORES_DIR = Path(_cores_dir_default())
CORE_BIN = _bin("xray", "PROXYHUB_CORE")
SINGBOX_BIN = _bin("sing-box", "PROXYHUB_SINGBOX")
ASSET_DIR = os.environ.get("XRAY_LOCATION_ASSET", str(Path(CORE_BIN).parent))
XRAY_LOGLEVEL = _setting("PROXYHUB_XRAY_LOGLEVEL", "warning")
RETENTION_DAYS = _setting("PROXYHUB_RETENTION_DAYS", 7, cast=int)
ACCESS_LOG_MAX_MB = _setting("PROXYHUB_ACCESS_LOG_MAX_MB", 10, cast=int)
CORE_LOG_MAX_MB = _setting("PROXYHUB_CORE_LOG_MAX_MB", 5, cast=int)
AUTO_SWITCH_INTERVAL = _setting("PROXYHUB_AUTO_SWITCH_INTERVAL", 12.0, cast=float)
AUTO_SWITCH_FAILS = _setting("PROXYHUB_AUTO_SWITCH_FAILS", 2, cast=int)
# необязательный пароль для панели/API (пусто = без пароля)
PASSWORD = _setting("PROXYHUB_PASSWORD", "")
TUN_CONFIG = DATA_DIR / "tun.json"
TUN_LOG = DATA_DIR / "tun.log"
TUN_LOG_MAX_MB = _setting("PROXYHUB_TUN_LOG_MAX_MB", 5, cast=int)
TUN_SERVICE = _setting("PROXYHUB_TUN_SERVICE", "proxyhub-tun")
TUN_UNIT_PATH = _setting("PROXYHUB_TUN_UNIT", "/etc/systemd/system/proxyhub-tun.service")
TUN_WIN_TASK = "ProxyHubTUN"

# Откуда запущена панель: loopback-режим (по умолчанию) или доступ из LAN.
LISTEN_HOST = _setting("PROXYHUB_WEB_HOST", "127.0.0.1")
WEB_HOST_EXPLICIT = "PROXYHUB_WEB_HOST" in os.environ or "proxyhub_web_host" in _CONFIG
# адрес, который попадает в PAC и отдаётся другим клиентам (пусто = LAN-IP машины)
PROXY_HOST = _setting("PROXYHUB_PROXY_HOST", "")
SOCKS_PORT = _setting("PROXYHUB_SOCKS_PORT", 2080, cast=int)
HTTP_PORT = _setting("PROXYHUB_HTTP_PORT", 2081, cast=int)
API_PORT = _setting("PROXYHUB_API_PORT", 10085, cast=int)
PROBE_BASE = _setting("PROXYHUB_PROBE_BASE", 21000, cast=int)
WATCHDOG_PORT = _setting("PROXYHUB_WATCHDOG_PORT", 10086, cast=int)
WEB_PORT = _setting("PROXYHUB_WEB_PORT", 8090, cast=int)

# Идентификатор установки (для single-instance и служебных файлов).
INSTANCE_ID = str(CONFIG_DIR)
LOCK_PATH = CONFIG_DIR / "instance.lock"
RUNTIME_PATH = CONFIG_DIR / "runtime.json"
SERVER_LOG = CONFIG_DIR / "server.log"
SECRET_KEY_FILE = CONFIG_DIR / "secret.key"


def ensure_config_dir() -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return CONFIG_DIR


def save_config(updates: dict) -> None:
    """Обновить config.json (ключи — имена переменных окружения в нижнем регистре)."""
    ensure_config_dir()
    path = CONFIG_DIR / "config.json"
    data = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        pass
    data.update(updates)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def secret_key() -> str:
    """Постоянный случайный ключ установки (для токенов/подписи)."""
    ensure_config_dir()
    try:
        value = SECRET_KEY_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    value = uuid.uuid4().hex
    SECRET_KEY_FILE.write_text(value, encoding="utf-8")
    try:
        os.chmod(SECRET_KEY_FILE, 0o600)
    except OSError:
        pass
    return value


def runtime_path_unlink_if_inactive() -> None:
    """Убрать runtime.json, если записанный в нём сервер уже не запущен."""
    try:
        from .platform import proc
        rt = json.loads(RUNTIME_PATH.read_text(encoding="utf-8"))
        if not proc.identity_alive(rt):
            RUNTIME_PATH.unlink(missing_ok=True)
    except Exception:
        pass
