import asyncio
import json
import os
import shutil
import time
from pathlib import Path

from . import config, db

TELEGRAM_DOMAINS = [
    "telegram.org",
    "telegram.me",
    "telegram.space",
    "telegram-cdn.org",
    "cdn-telegram.org",
    "t.me",
    "telegram.dog",
    "telesco.pe",
    "telegra.ph",
    "graph.org",
    "tg.dev",
    "tdesktop.com",
    "desktop.telegram.org",
]

TELEGRAM_CIDRS = [
    "91.105.192.0/23",
    "91.108.4.0/22",
    "91.108.8.0/22",
    "91.108.12.0/22",
    "91.108.16.0/22",
    "91.108.20.0/22",
    "91.108.56.0/22",
    "149.154.160.0/20",
    "185.76.151.0/24",
    "2001:67c:4e8::/48",
    "2001:b28:f23c::/48",
    "2001:b28:f23d::/48",
    "2001:b28:f23f::/48",
]

MODES = ("all", "telegram")


def build_config(mode: str = "all") -> dict:
    if mode not in MODES:
        raise ValueError(f"неизвестный режим TUN: {mode}")
    xray_path = str(Path(config.CORE_BIN).resolve())

    if mode == "all":
        dns_rules = [{"domain_suffix": ["lan", "local", "home.arpa"], "server": "local"}]
        dns_final = "remote"
        route_rules = []
        route_final = "proxy"
    else:
        dns_rules = [{"domain_suffix": TELEGRAM_DOMAINS, "server": "remote"}]
        dns_final = "local"
        route_rules = [
            {"domain_suffix": TELEGRAM_DOMAINS, "outbound": "proxy"},
            {"ip_cidr": TELEGRAM_CIDRS, "outbound": "proxy"},
        ]
        route_final = "direct"

    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": {
            "servers": [
                {"type": "local", "tag": "local"},
                {
                    "type": "tcp",
                    "tag": "remote",
                    "server": "1.1.1.1",
                    "detour": "proxy",
                },
            ],
            "rules": dns_rules,
            "final": dns_final,
            "strategy": "ipv4_only",
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "interface_name": "proxyhub0",
                "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
                "mtu": 9000,
                "auto_route": True,
                "strict_route": True,
                "stack": "system",
            }
        ],
        "outbounds": [
            {
                "type": "socks",
                "tag": "proxy",
                "server": config.LISTEN_HOST,
                "server_port": config.SOCKS_PORT,
                "version": "5",
            },
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "auto_detect_interface": True,
            "find_process": True,
            "default_domain_resolver": "local",
            "final": route_final,
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": True, "outbound": "direct"},
                # сам Xray не должен попадать в TUN, иначе петля до сервера подписки
                {"process_path": [xray_path], "outbound": "direct"},
                *route_rules,
            ],
        },
    }


def write_config(mode: str = "all") -> dict:
    cfg = build_config(mode)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.TUN_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    return cfg


def _systemctl() -> str:
    return shutil.which("systemctl") or "/usr/bin/systemctl"


def is_installed() -> bool:
    return os.path.exists(config.TUN_UNIT_PATH) and os.path.exists(config.SINGBOX_BIN)


async def _run(cmd: list[str], timeout: float = 10.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (
            proc.returncode if proc.returncode is not None else 1,
            out.decode("utf-8", "replace").strip(),
            err.decode("utf-8", "replace").strip(),
        )
    except FileNotFoundError:
        return 127, "", f"команда не найдена: {cmd[0]}"
    except asyncio.TimeoutError:
        return 124, "", "таймаут команды"


async def _is_active() -> bool:
    rc, out, _ = await _run([_systemctl(), "is-active", config.TUN_SERVICE], timeout=5)
    return rc == 0 and out == "active"


async def _command(action: str) -> tuple[int, str, str]:
    return await _run(
        ["sudo", "-n", _systemctl(), action, config.TUN_SERVICE],
        timeout=15,
    )


def _explain_error(rc: int, err: str) -> str:
    low = err.lower()
    if "password is required" in low or "not allowed" in low or "terminal is required" in low or "a password is required" in low:
        return "нет прав на управление TUN: выполните один раз `sudo bash scripts/setup-tun.sh`"
    if "not found" in low or "not loaded" in low or "could not be found" in low:
        return "TUN-сервис не установлен: выполните один раз `sudo bash scripts/setup-tun.sh`"
    return err or f"systemctl завершился с кодом {rc}"


_status_cache: dict[str, object] = {"ts": 0.0, "value": None}


async def status(force: bool = False) -> dict:
    now = time.monotonic()
    if not force and _status_cache["value"] is not None and now - float(_status_cache["ts"]) < 2.0:
        return dict(_status_cache["value"])  # type: ignore[arg-type]
    installed = is_installed()
    running = await _is_active() if installed else False
    value = {
        "installed": installed,
        "available": os.path.exists(config.SINGBOX_BIN),
        "running": running,
        "mode": db.get_setting("tun_mode", "all"),
        "modes": list(MODES),
    }
    _status_cache["ts"] = now
    _status_cache["value"] = value
    return dict(value)


async def start(mode: str = "all") -> dict:
    if mode not in MODES:
        raise ValueError(f"неизвестный режим TUN: {mode}")
    if not is_installed():
        raise RuntimeError(
            "TUN-режим не настроен: выполните один раз `sudo bash scripts/setup-tun.sh`"
        )
    write_config(mode)
    rc, out, err = await _command("restart")
    if rc != 0:
        raise RuntimeError(_explain_error(rc, err))
    db.set_setting("tun_mode", mode)
    db.add_event("info", f"TUN включён (режим: {mode})")
    _status_cache["ts"] = 0.0
    return await status(force=True)


async def stop(quiet: bool = False) -> dict:
    if not is_installed():
        return await status(force=True)
    if not await _is_active():
        return await status(force=True)
    rc, out, err = await _command("stop")
    if rc != 0:
        if quiet:
            return await status(force=True)
        raise RuntimeError(_explain_error(rc, err))
    db.add_event("info", "TUN выключен")
    _status_cache["ts"] = 0.0
    return await status(force=True)
