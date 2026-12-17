import asyncio
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import config, db

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_LEVEL_RE = re.compile(r"\b(fatal|panic|error|warn(?:ing)?|info|debug|trace)\b", re.I)
# Пробные замеры задержки дёргают все узлы подписки, включая мёртвые;
# их таймауты через direct дублируют ошибки Xray и засоряют журнал.
_NOISY_LOG = (
    "using outbound/direct[direct]: dial tcp",
)

_log_task: asyncio.Task | None = None
_log_offset = 0
_log_inode: tuple[int, int] | None = None


def build_config() -> dict:
    xray_path = str(Path(config.CORE_BIN).resolve())

    return {
        "log": {
            "level": "warn",
            "timestamp": True,
            "output": str(config.TUN_LOG),
        },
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
            "rules": [{"domain_suffix": ["lan", "local", "home.arpa"], "server": "local"}],
            "final": "remote",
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
            "final": "proxy",
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": True, "outbound": "direct"},
                # сам Xray не должен попадать в TUN, иначе петля до сервера подписки
                {"process_path": [xray_path], "outbound": "direct"},
            ],
        },
    }


def write_config() -> dict:
    cfg = build_config()
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.TUN_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    db.secure_path(config.TUN_CONFIG)
    try:
        if config.TUN_LOG.exists() and config.TUN_LOG.stat().st_size > config.TUN_LOG_MAX_MB * 1024 * 1024:
            config.TUN_LOG.write_bytes(b"")
    except OSError:
        pass
    try:
        config.TUN_LOG.touch(exist_ok=True)
    except OSError:
        pass
    db.secure_path(config.TUN_LOG)
    return cfg


def _level(line: str) -> str:
    m = _LEVEL_RE.search(line)
    if m:
        word = m.group(1).lower()
        if word in ("fatal", "panic", "error"):
            return "error"
        if word.startswith("warn"):
            return "warn"
        if word in ("debug", "trace"):
            return "debug"
        return "info"
    low = line.lower()
    if "fatal" in low:
        return "error"
    if "warn" in low:
        return "warn"
    if "debug" in low:
        return "debug"
    return "info"


def parse_log_lines(text: str) -> list[tuple[str, str]]:
    items = []
    for line in text.splitlines():
        line = _ANSI_RE.sub("", line).strip()
        if not line or any(s in line for s in _NOISY_LOG):
            continue
        items.append((_level(line), line))
    return items


def start_log_tailer(at_end: bool = True) -> None:
    global _log_task, _log_offset, _log_inode
    if _log_task and not _log_task.done():
        return
    try:
        st = config.TUN_LOG.stat()
        _log_inode = (st.st_dev, st.st_ino)
        _log_offset = max(0, st.st_size - 64 * 1024) if at_end else 0
    except FileNotFoundError:
        _log_inode = None
        _log_offset = 0
    _log_task = asyncio.create_task(_tail_log())


async def stop_log_tailer() -> None:
    global _log_task
    if _log_task:
        _log_task.cancel()
        try:
            await _log_task
        except (asyncio.CancelledError, Exception):
            pass
        _log_task = None


async def _tail_log() -> None:
    global _log_offset, _log_inode
    try:
        while True:
            await asyncio.sleep(0.5)
            try:
                st = config.TUN_LOG.stat()
            except FileNotFoundError:
                continue
            inode = (st.st_dev, st.st_ino)
            if inode != _log_inode or st.st_size < _log_offset:
                _log_inode = inode
                _log_offset = 0
            if st.st_size == _log_offset:
                continue
            try:
                with config.TUN_LOG.open("rb") as f:
                    f.seek(_log_offset)
                    chunk = f.read()
                    _log_offset = f.tell()
            except OSError:
                continue
            batch = parse_log_lines(chunk.decode("utf-8", "replace"))
            if batch:
                db.add_events(batch)
    except asyncio.CancelledError:
        raise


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
_demo_running = False


async def status(force: bool = False) -> dict:
    if config.DEMO:
        return {"installed": True, "available": True, "running": _demo_running}
    now = time.monotonic()
    if not force and _status_cache["value"] is not None and now - float(_status_cache["ts"]) < 2.0:
        return dict(_status_cache["value"])  # type: ignore[arg-type]
    installed = is_installed()
    running = await _is_active() if installed else False
    value = {
        "installed": installed,
        "available": os.path.exists(config.SINGBOX_BIN),
        "running": running,
    }
    _status_cache["ts"] = now
    _status_cache["value"] = value
    return dict(value)


async def start() -> dict:
    global _demo_running
    if config.DEMO:
        _demo_running = True
        db.set_setting("tun_wanted", "1")
        return await status()
    if not is_installed():
        raise RuntimeError(
            "TUN-режим не настроен: выполните один раз `sudo bash scripts/setup-tun.sh`"
        )
    write_config()
    rc, out, err = await _command("restart")
    if rc != 0:
        raise RuntimeError(_explain_error(rc, err))
    db.set_setting("tun_wanted", "1")
    db.add_event("info", "TUN включён")
    _status_cache["ts"] = 0.0
    return await status(force=True)


async def stop(quiet: bool = False) -> dict:
    global _demo_running
    if not quiet:
        db.set_setting("tun_wanted", "0")
    if config.DEMO:
        _demo_running = False
        return await status()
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
