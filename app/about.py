"""Сведения об установленном клиенте для панели."""
import platform
import re
from functools import lru_cache
from pathlib import Path

from . import bootstrap, config, installation, tun

_VERSION = re.compile(r"^(?:Xray |sing-box version )v?(\d+(?:\.\d+){1,3}(?:[-+][\w.-]+)?)(?:\s|$)", re.ASCII)


def _file_revision(filename: str) -> tuple:
    path = Path(filename)
    try:
        stat = path.stat()
        return filename, stat.st_mtime_ns, stat.st_size, stat.st_ino
    except OSError:
        return (filename,)


@lru_cache(maxsize=4)
def _component_versions(xray_revision: tuple, singbox_revision: tuple) -> dict:
    components = {}
    for item in bootstrap.verify_cores():
        if item["name"] not in ("xray", "sing-box"):
            continue
        match = _VERSION.match(item["version"]) if item["runs"] else None
        components[item["name"]] = {
            "status": "ok" if match else "unknown" if item["exists"] else "missing",
            "version": match[1] if match else None,
        }
    return components


def information() -> dict:
    components = (
        {name: {"status": "demo", "version": None} for name in ("xray", "sing-box")}
        if config.DEMO else
        _component_versions(_file_revision(config.CORE_BIN), _file_revision(config.SINGBOX_BIN))
    )
    return {
        "version": installation.PACKAGE_VERSION,
        "system": " ".join((platform.system(), platform.release())).strip(),
        "architecture": platform.machine(),
        "frozen": config.FROZEN,
        "demo": config.DEMO,
        "tun_installed": not config.DEMO and tun.is_installed(),
        "components": components,
    }
