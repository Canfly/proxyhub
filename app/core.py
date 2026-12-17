import asyncio
import json
import os
import re
import shutil
import signal
from pathlib import Path

from . import config, db

_NOISY_LOG = (
    "transport/internet/websocket: failed to dial",
    "transport/internet/grpc: failed to dial",
    "common/errors: The feature ",
)
_LEVEL_RE = re.compile(r"\[(fatal|error|warn(?:ing)?|info|debug)\]", re.I)


def build_config(nodes: list[dict], selected: str | None = None) -> dict:
    if not nodes:
        raise ValueError("нет узлов")
    tags = [n["tag"] for n in nodes]
    if len(set(tags)) != len(tags):
        raise ValueError("в списке узлов есть одинаковые теги")
    if selected not in tags:
        selected = tags[0]

    outbounds = []
    for n in nodes:
        ob = dict(n["outbound"])
        ob["tag"] = n["tag"]
        outbounds.append(ob)
    # Xray при отсутствии совпавшего правила использует первый outbound,
    # поэтому выбранный узел ставим первым.
    outbounds.sort(key=lambda o: 0 if o["tag"] == selected else 1)
    outbounds.append({"tag": "direct", "protocol": "freedom"})
    outbounds.append({"tag": "block", "protocol": "blackhole"})

    sniffing = {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": True}
    # Прокси слушают на всех интерфейсах (0.0.0.0), чтобы PAC-файл работал
    # и для других устройств в LAN. API остаётся только на localhost.
    inbounds = [
        {
            "tag": "socks-in",
            "listen": "0.0.0.0",
            "port": config.SOCKS_PORT,
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": True},
            "sniffing": sniffing,
        },
        {
            "tag": "http-in",
            "listen": "0.0.0.0",
            "port": config.HTTP_PORT,
            "protocol": "http",
            "settings": {"allowTransparent": False},
            "sniffing": sniffing,
        },
        {
            "tag": "api",
            "listen": config.LISTEN_HOST,
            "port": config.API_PORT,
            "protocol": "dokodemo-door",
            "settings": {"address": config.LISTEN_HOST},
        },
    ]

    rules = []
    for i, tag in enumerate(tags):
        inbounds.append({
            "tag": f"probe-{i}",
            "listen": config.LISTEN_HOST,
            "port": config.PROBE_BASE + i,
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": False},
        })
        rules.append({"type": "field", "inboundTag": [f"probe-{i}"], "outboundTag": tag})

    rules.append({"type": "field", "inboundTag": ["api"], "outboundTag": "api"})
    rules.append({"type": "field", "ip": ["127.0.0.0/8", "::1/128"], "outboundTag": "direct"})
    rules.append({"type": "field", "network": "tcp,udp", "outboundTag": selected})

    return {
        "log": {
            "loglevel": config.XRAY_LOGLEVEL,
            "access": str(config.ACCESS_LOG),
            "error": "",
        },
        "stats": {},
        "api": {"tag": "api", "services": ["StatsService"]},
        "policy": {
            "system": {
                "statsInboundUplink": True,
                "statsInboundDownlink": True,
                "statsOutboundUplink": True,
                "statsOutboundDownlink": True,
            }
        },
        "inbounds": inbounds,
        "outbounds": outbounds,
        "routing": {"domainStrategy": "AsIs", "rules": rules},
    }


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _is_our_core(pid: int) -> bool:
    if not _pid_alive(pid):
        return False
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return False
    return "xray" in cmd and str(config.CORE_CONFIG) in cmd


def _level(line: str) -> str:
    m = _LEVEL_RE.search(line)
    if m:
        word = m.group(1).lower()
        if word in ("fatal", "error"):
            return "error"
        if word.startswith("warn"):
            return "warn"
        if word == "debug":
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


class Core:
    """Управляет процессом Xray.

    Xray запускается в отдельной сессии и пишет stdout/stderr в data/xray.log,
    поэтому панель можно перезапускать без обрыва VPN: новый процесс панели
    находит работающий Xray по data/xray.pid и «усыновляет» его.
    """

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.adopted_pid: int | None = None
        self.reader: asyncio.Task | None = None
        self.waiter: asyncio.Task | None = None
        self._log_offset = 0
        self._stopping = False
        self._demo_running = False

    @property
    def pid(self) -> int | None:
        if self.proc is not None and self.proc.returncode is None:
            return self.proc.pid
        return self.adopted_pid

    @property
    def running(self) -> bool:
        if config.DEMO:
            return self._demo_running
        if self.proc is not None:
            if self.proc.returncode is None:
                return True
        if self.adopted_pid:
            if _is_our_core(self.adopted_pid):
                return True
            self.adopted_pid = None
        return False

    def _binary(self) -> str:
        if os.path.exists(config.CORE_BIN):
            return config.CORE_BIN
        return shutil.which(config.CORE_BIN) or config.CORE_BIN

    async def adopt(self) -> bool:
        """Подхватить Xray, оставшийся работать от предыдущего запуска панели."""
        if config.DEMO:
            return False
        try:
            pid = int(config.CORE_PID.read_text().strip())
        except (OSError, ValueError):
            return False
        if not _is_our_core(pid):
            try:
                config.CORE_PID.unlink()
            except OSError:
                pass
            return False
        self.adopted_pid = pid
        self._start_log_tailer(at_end=True)
        db.add_event("info", f"xray уже запущен (pid {pid}), панель подключилась к нему")
        return True

    def _start_log_tailer(self, at_end: bool = False) -> None:
        if self.reader and not self.reader.done():
            return
        if at_end:
            try:
                self._log_offset = config.CORE_LOG.stat().st_size
            except FileNotFoundError:
                self._log_offset = 0
        self.reader = asyncio.create_task(self._tail_log())

    async def _tail_log(self) -> None:
        try:
            while True:
                await asyncio.sleep(0.5)
                try:
                    size = config.CORE_LOG.stat().st_size
                except FileNotFoundError:
                    continue
                if size < self._log_offset:
                    self._log_offset = 0
                if size == self._log_offset:
                    continue
                try:
                    with config.CORE_LOG.open("rb") as f:
                        f.seek(self._log_offset)
                        chunk = f.read()
                        self._log_offset = f.tell()
                except OSError:
                    continue
                batch = []
                for line in chunk.decode("utf-8", "replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    if any(s in line for s in _NOISY_LOG):
                        continue
                    batch.append((_level(line), line))
                if batch:
                    db.add_events(batch)
        except asyncio.CancelledError:
            raise

    async def _wait_owned(self, proc: asyncio.subprocess.Process) -> None:
        rc = await proc.wait()
        try:
            pid = int(config.CORE_PID.read_text().strip())
            if pid == proc.pid:
                config.CORE_PID.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        if not self._stopping:
            db.add_event("warn", f"xray завершился (код {rc})")
        self.proc = None

    async def start(self, cfg: dict) -> dict:
        if config.DEMO:
            self._demo_running = True
            return {"ok": True, "demo": True}
        await self.stop()
        self._stopping = False
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        db.secure_path(config.DATA_DIR, is_dir=True)

        tmp = config.CORE_CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
        db.secure_path(tmp)
        tmp.replace(config.CORE_CONFIG)
        db.secure_path(config.CORE_CONFIG)
        # старый Xray уже остановлен — можно безопасно ротировать большие логи
        try:
            if config.ACCESS_LOG.exists() and config.ACCESS_LOG.stat().st_size > config.ACCESS_LOG_MAX_MB * 1024 * 1024:
                config.ACCESS_LOG.replace(config.ACCESS_LOG.with_suffix(".log.1"))
        except OSError:
            pass
        try:
            if config.CORE_LOG.exists() and config.CORE_LOG.stat().st_size > config.CORE_LOG_MAX_MB * 1024 * 1024:
                config.CORE_LOG.write_bytes(b"")
        except OSError:
            pass
        config.ACCESS_LOG.touch(exist_ok=True)
        db.secure_path(config.ACCESS_LOG)
        config.CORE_LOG.touch(exist_ok=True)
        db.secure_path(config.CORE_LOG)
        self._log_offset = config.CORE_LOG.stat().st_size

        env = {**os.environ, "XRAY_LOCATION_ASSET": config.ASSET_DIR}
        binary = self._binary()
        try:
            with config.CORE_LOG.open("ab") as logf:
                proc = await asyncio.create_subprocess_exec(
                    binary, "run", "-c", str(config.CORE_CONFIG),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=logf,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                )
        except FileNotFoundError:
            db.add_event("error", f"ядро не найдено: {binary}")
            return {"ok": False, "error": f"ядро не найдено: {binary}"}
        except OSError as exc:
            db.add_event("error", f"не удалось запустить xray: {exc}")
            return {"ok": False, "error": f"не удалось запустить xray: {exc}"}

        self.proc = proc
        config.CORE_PID.write_text(str(proc.pid))
        db.secure_path(config.CORE_PID)
        self._start_log_tailer(at_end=False)
        self.waiter = asyncio.create_task(self._wait_owned(proc))

        # даём Xray мгновение на ошибки конфига/занятые порты
        await asyncio.sleep(0.6)
        if proc.returncode is not None:
            self.proc = None
            db.add_event("error", f"xray не запустился (код {proc.returncode})")
            return {"ok": False, "error": f"xray завершился с кодом {proc.returncode}; подробности в логах"}

        db.add_event("info", f"xray запущен (pid {proc.pid})")
        return {"ok": True, "pid": proc.pid}

    async def stop(self) -> None:
        if config.DEMO:
            self._demo_running = False
            return
        self._stopping = True
        was_running = self.running
        if self.waiter:
            self.waiter.cancel()
            self.waiter = None
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        if self.adopted_pid:
            pid = self.adopted_pid
            self.adopted_pid = None
            try:
                os.kill(pid, signal.SIGTERM)
                for _ in range(50):
                    if not _pid_alive(pid):
                        break
                    await asyncio.sleep(0.1)
                else:
                    os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.proc = None
        if self.reader:
            self.reader.cancel()
            try:
                await self.reader
            except (asyncio.CancelledError, Exception):
                pass
            self.reader = None
        try:
            config.CORE_PID.unlink(missing_ok=True)
        except OSError:
            pass
        if was_running:
            db.add_event("info", "xray остановлен")
