import asyncio
import json
import os
import shutil

from . import config, db


def build_config(nodes: list[dict], selected: str | None = None) -> dict:
    if not nodes:
        raise ValueError("нет узлов")
    tags = [n["tag"] for n in nodes]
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
        "log": {"loglevel": "info", "access": str(config.ACCESS_LOG), "error": ""},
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


class Core:
    """Управляет процессом Xray и читает его stdout/stderr в таблицу событий."""

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def _binary(self) -> str:
        if os.path.exists(config.CORE_BIN):
            return config.CORE_BIN
        return shutil.which(config.CORE_BIN) or config.CORE_BIN

    async def start(self, cfg: dict) -> dict:
        await self.stop()
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        config.CORE_CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
        config.ACCESS_LOG.touch(exist_ok=True)

        env = {**os.environ, "XRAY_LOCATION_ASSET": config.ASSET_DIR}
        binary = self._binary()
        try:
            self.proc = await asyncio.create_subprocess_exec(
                binary, "run", "-c", str(config.CORE_CONFIG),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
        except FileNotFoundError:
            db.add_event("error", f"ядро не найдено: {binary}")
            return {"ok": False, "error": f"ядро не найдено: {binary}"}

        db.add_event("info", f"xray запущен (pid {self.proc.pid})")
        self.reader = asyncio.create_task(self._pump())
        return {"ok": True, "pid": self.proc.pid}

    async def _pump(self) -> None:
        assert self.proc and self.proc.stdout
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                db.add_event(_level(text), text)
        if self.proc:
            db.add_event("warn", f"xray завершился (код {self.proc.returncode})")

    async def stop(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self.proc.kill()
            db.add_event("info", "xray остановлен")
        self.proc = None
        if self.reader:
            self.reader.cancel()
            self.reader = None


def _level(line: str) -> str:
    low = line.lower()
    if "error" in low or "fatal" in low:
        return "error"
    if "warn" in low:
        return "warn"
    if "debug" in low:
        return "debug"
    return "info"
