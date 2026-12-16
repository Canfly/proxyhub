import asyncio
import datetime
import hashlib
import json
import os
import random
import re
import time

from . import config, db

ACCESS_RE = re.compile(
    r"^(?:(?P<ts>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+)?from\s+(?P<src>\S+)\s+accepted\s+(?P<net>[a-z]+):(?P<dest>\S+)\s+\[(?P<inbound>[^\]\s]+)\s+(?:->|>>)\s+(?P<outbound>[^\]\s]+)\]"
)


class Collector:
    def __init__(self, core):
        self.core = core
        self.tasks: list[asyncio.Task] = []
        self.selected = ""
        self._last_traffic = {"up": 0, "down": 0}
        self._prev_stats: tuple[int, int, float] | None = None
        self._log_offset = 0

    async def start(self) -> None:
        self.tasks = [
            asyncio.create_task(self._traffic_loop()),
            asyncio.create_task(self._connections_loop()),
            asyncio.create_task(self._latency_loop()),
        ]

    async def stop(self) -> None:
        tasks, self.tasks = self.tasks, []
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def probe_port(self, tag: str) -> int | None:
        try:
            idx = db.list_node_tags().index(tag)
        except ValueError:
            return None
        return config.PROBE_BASE + idx

    def on_core_start(self) -> None:
        self._prev_stats = None
        try:
            self._log_offset = config.ACCESS_LOG.stat().st_size
        except FileNotFoundError:
            self._log_offset = 0

    # --- трафик через Xray StatsService ---

    async def _traffic_loop(self) -> None:
        while True:
            try:
                if config.DEMO:
                    self._last_traffic = {
                        "up": random.randint(2_000, 60_000),
                        "down": random.randint(20_000, 900_000),
                    }
                    db.add_traffic(self._last_traffic["up"], self._last_traffic["down"])
                elif self.core.running:
                    totals = await self._stats_totals()
                    now = time.time()
                    if totals is not None:
                        if self._prev_stats:
                            dt = max(0.5, now - self._prev_stats[2])
                            up = max(0, int((totals[0] - self._prev_stats[0]) / dt))
                            down = max(0, int((totals[1] - self._prev_stats[1]) / dt))
                            self._last_traffic = {"up": up, "down": down}
                            db.add_traffic(up, down)
                        self._prev_stats = (totals[0], totals[1], now)
            except Exception as exc:
                db.add_event("error", f"traffic: {exc}")
            await asyncio.sleep(2)

    async def _stats_totals(self) -> tuple[int, int] | None:
        env = {**os.environ, "XRAY_LOCATION_ASSET": config.ASSET_DIR}
        binary = config.CORE_BIN if os.path.exists(config.CORE_BIN) else "xray"
        try:
            proc = await asyncio.create_subprocess_exec(
                binary, "api", "statsquery",
                "--server", f"{config.LISTEN_HOST}:{config.API_PORT}",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
        except Exception:
            return None
        try:
            data = json.loads(out.decode("utf-8", "replace"))
        except Exception:
            return None
        up = down = 0
        for stat in data.get("stat") or []:
            name = stat.get("name") or ""
            try:
                value = int(stat.get("value") or 0)
            except (TypeError, ValueError):
                continue
            # считаем только пользовательский трафик (SOCKS/HTTP входы),
            # без пробных замеров задержки и служебного API
            if not (name.startswith("inbound>>>socks-in>>>") or name.startswith("inbound>>>http-in>>>")):
                continue
            if name.endswith(">>>traffic>>>uplink"):
                up += value
            elif name.endswith(">>>traffic>>>downlink"):
                down += value
        return up, down

    # --- соединения из access-лога Xray ---

    async def _connections_loop(self) -> None:
        while True:
            try:
                if config.DEMO:
                    db.sync_connections(_demo_connections())
                elif self.core.running:
                    self._tail_access_log()
                    db.close_stale_conns(120)
            except Exception as exc:
                db.add_event("error", f"connections: {exc}")
            await asyncio.sleep(2)

    def _tail_access_log(self) -> None:
        path = config.ACCESS_LOG
        if not path.exists():
            return
        size = path.stat().st_size
        if size < self._log_offset:
            self._log_offset = 0
        if size == self._log_offset:
            return
        with path.open("r", errors="replace") as f:
            f.seek(self._log_offset)
            chunk = f.read()
            self._log_offset = f.tell()
        now = time.time()
        rows = []
        for line in chunk.splitlines():
            m = ACCESS_RE.search(line.strip())
            if not m:
                continue
            inbound = m.group("inbound")
            if inbound.startswith("probe-") or inbound == "api":
                continue
            src = str(m.group("src"))
            # access-лог пишет src как tcp:127.0.0.1:12345 или tcp:192.168.1.5:12345
            src_addr = src.split(":", 1)[1] if src.startswith(("tcp:", "udp:")) else src
            if src_addr.startswith("["):
                src_host = src_addr.split("]", 1)[0].lstrip("[")
            else:
                src_host = src_addr.rsplit(":", 1)[0]
            is_local = src_host == "::1" or src_host.startswith("127.")
            inbound_tag = inbound if is_local else f"{inbound} ({src_host})"
            started = now
            ts_text = m.group("ts")
            if ts_text:
                try:
                    fmt = "%Y/%m/%d %H:%M:%S.%f" if "." in ts_text else "%Y/%m/%d %H:%M:%S"
                    started = datetime.datetime.strptime(ts_text, fmt).timestamp()
                except ValueError:
                    started = now
            cid = hashlib.sha1(line.strip().encode("utf-8", "replace")).hexdigest()[:20]
            rows.append((
                cid, started, m.group("dest"), m.group("net"),
                m.group("outbound"), inbound_tag,
            ))
        if rows:
            db.insert_conns(rows)

    # --- задержка до каждого узла через отдельный пробный SOCKS-вход ---

    async def _latency_loop(self) -> None:
        sem = asyncio.Semaphore(20)
        while True:
            try:
                if config.DEMO:
                    for node in db.list_nodes():
                        base = 40 + (hash(node["tag"]) % 120)
                        ok = random.random() > 0.05
                        db.add_latency(node["tag"], base + random.randint(-15, 25) if ok else None, ok)
                elif self.core.running:
                    nodes = db.list_nodes()

                    async def probe_one(i: int, tag: str) -> None:
                        async with sem:
                            delay = await self._probe(config.PROBE_BASE + i)
                        db.add_latency(tag, delay, delay is not None)

                    # параллельно, иначе 100+ узлов проверяются минутами
                    await asyncio.gather(
                        *(probe_one(i, n["tag"]) for i, n in enumerate(nodes)),
                        return_exceptions=True,
                    )
            except Exception as exc:
                db.add_event("error", f"latency: {exc}")
            await asyncio.sleep(30)

    async def _probe(self, port: int) -> int | None:
        cmd = [
            "curl", "-sS", "-o", "/dev/null", "-w", "%{http_code} %{time_total}",
            "--max-time", "5", "-x", f"socks5h://{config.LISTEN_HOST}:{port}",
            "https://www.gstatic.com/generate_204",
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=7)
        except Exception:
            return None
        parts = out.decode("utf-8", "replace").split()
        if len(parts) != 2 or parts[0] != "204":
            return None
        try:
            return int(float(parts[1]) * 1000)
        except ValueError:
            return None


_DEMO_TAGS = ["🇳🇱 Amsterdam", "🇩🇪 Frankfurt", "🇫🇮 Helsinki", "🇹🇷 Istanbul"]
_DEMO_HOSTS = ["youtube.com", "github.com", "api.telegram.org", "discord.com", "x.com"]


def _demo_connections() -> list[dict]:
    now = time.time()
    items = []
    for i in range(random.randint(3, 12)):
        items.append({
            "id": f"demo-{int(now) - i}-{i}",
            "start": now - random.randint(1, 300),
            "metadata": {
                "host": random.choice(_DEMO_HOSTS),
                "destinationPort": random.choice(["443", "443", "80"]),
                "network": "tcp",
            },
            "chains": [random.choice(_DEMO_TAGS)],
            "rule": "final",
            "upload": random.randint(1_000, 200_000),
            "download": random.randint(10_000, 5_000_000),
        })
    return items
