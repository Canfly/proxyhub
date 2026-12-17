import os
from tempfile import TemporaryDirectory
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = os.environ.get("PROXYHUB_DEMO", "0") == "1"
_demo_dir = TemporaryDirectory(prefix="proxyhub-demo-") if DEMO else None
DATA_DIR = Path(_demo_dir.name) if _demo_dir else ROOT / "data"
STATIC_DIR = ROOT / "static"
BIN_DIR = ROOT / "bin"

DB_PATH = DATA_DIR / "proxyhub.db"
CORE_CONFIG = DATA_DIR / "xray.json"
CORE_LOG = DATA_DIR / "xray.log"
CORE_PID = DATA_DIR / "xray.pid"
ACCESS_LOG = DATA_DIR / "access.log"
HWID_FILE = DATA_DIR / "hwid"

CORE_BIN = os.environ.get("PROXYHUB_CORE", str(BIN_DIR / "xray"))
ASSET_DIR = os.environ.get("XRAY_LOCATION_ASSET", str(BIN_DIR))
XRAY_LOGLEVEL = os.environ.get("PROXYHUB_XRAY_LOGLEVEL", "warning")
RETENTION_DAYS = int(os.environ.get("PROXYHUB_RETENTION_DAYS", "7"))
ACCESS_LOG_MAX_MB = int(os.environ.get("PROXYHUB_ACCESS_LOG_MAX_MB", "10"))
CORE_LOG_MAX_MB = int(os.environ.get("PROXYHUB_CORE_LOG_MAX_MB", "5"))
AUTO_SWITCH_INTERVAL = float(os.environ.get("PROXYHUB_AUTO_SWITCH_INTERVAL", "12"))
AUTO_SWITCH_FAILS = int(os.environ.get("PROXYHUB_AUTO_SWITCH_FAILS", "2"))
# необязательный пароль для панели/API (пусто = без пароля)
PASSWORD = os.environ.get("PROXYHUB_PASSWORD", "")
SINGBOX_BIN = os.environ.get("PROXYHUB_SINGBOX", str(BIN_DIR / "sing-box"))
TUN_CONFIG = DATA_DIR / "tun.json"
TUN_LOG = DATA_DIR / "tun.log"
TUN_LOG_MAX_MB = int(os.environ.get("PROXYHUB_TUN_LOG_MAX_MB", "5"))
TUN_SERVICE = os.environ.get("PROXYHUB_TUN_SERVICE", "proxyhub-tun")
TUN_UNIT_PATH = "/etc/systemd/system/proxyhub-tun.service"

LISTEN_HOST = "127.0.0.1"
# адрес, который попадает в PAC и отдаётся другим клиентам (пусто = LAN-IP машины)
PROXY_HOST = os.environ.get("PROXYHUB_PROXY_HOST", "")
SOCKS_PORT = int(os.environ.get("PROXYHUB_SOCKS_PORT", "2080"))
HTTP_PORT = int(os.environ.get("PROXYHUB_HTTP_PORT", "2081"))
API_PORT = int(os.environ.get("PROXYHUB_API_PORT", "10085"))
PROBE_BASE = int(os.environ.get("PROXYHUB_PROBE_BASE", "21000"))
WATCHDOG_PORT = int(os.environ.get("PROXYHUB_WATCHDOG_PORT", "10086"))
WEB_PORT = int(os.environ.get("PROXYHUB_WEB_PORT", "8090"))
