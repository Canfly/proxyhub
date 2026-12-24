import asyncio
import datetime
import hashlib
import json
import os
import random
import re
import ssl
import time

import httpx

from . import config, db

ACCESS_RE = re.compile(
    r"^(?:(?P<ts>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+)?from\s+(?P<src>\S+)\s+accepted\s+(?P<net>[a-z]+):(?P<dest>\S+)\s+\[(?P<inbound>[^\]\s]+)\s+(?:->|>>)\s+(?P<outbound>[^\]\s]+)\]"
)
LATENCY_MAX_AGE = 600
RESERVE_INTERVAL = 90
RESERVE_COUNT = 3
CATALOG_BATCH = 4
CATALOG_INTERVAL = 12


class Collector:
    def __init__(self, core):
        self.core = core
        self.tasks: list[asyncio.Task] = []
        self.selected = ""
        self._last_traffic = {"up": 0, "down": 0}
        self.traffic_point = None
        self.route_started_at = 0.0
        self._prev_stats: tuple[int, int, float] | None = None
        self._log_offset = 0
        self._probe_pid: int | None = None
        self._probe_ports: dict[str, int] = {}
        self._probes: dict[str, asyncio.Task[int | None]] = {}
        self._catalog_until = 0.0
        self._catalog_next_batch = 0.0
        self._catalog_pending: set[str] = set()
        self._probe_tls = ssl.create_default_context()

    async def start(self) -> None:
        self.tasks = [
            asyncio.create_task(self._traffic_loop()),
            asyncio.create_task(self._connections_loop()),
            asyncio.create_task(self._catalog_loop()),
            asyncio.create_task(self._reserve_loop()),
            asyncio.create_task(self._active_health_loop()),
        ]

    async def stop(self) -> None:
        tasks, self.tasks = self.tasks, []
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        probes = self._cancel_probes()
        if probes:
            await asyncio.gather(*probes, return_exceptions=True)

    def _cancel_probes(self) -> list[asyncio.Task]:
        probes = list(self._probes.values())
        self._probes.clear()
        for probe in probes:
            probe.cancel()
        return probes

    def on_core_start(self, tags: list[str]) -> None:
        self.route_started_at = time.time()
        self._last_traffic = {"up": 0, "down": 0}
        self._prev_stats = None
        self._cancel_probes()
        self._probe_pid = self.core.pid
        self._probe_ports = {tag: config.PROBE_BASE + index for index, tag in enumerate(tags)}
        try:
            self._log_offset = config.ACCESS_LOG.stat().st_size
        except FileNotFoundError:
            self._log_offset = 0

    # --- трафик через Xray StatsService ---

    async def _traffic_loop(self) -> None:
        while True:
            try:
                if config.DEMO and self.core.running:
                    self._last_traffic = {
                        "up": random.randint(2_000, 60_000),
                        "down": random.randint(20_000, 900_000),
                    }
                    timestamp = db.add_traffic(self._last_traffic["up"], self._last_traffic["down"])
                    self.traffic_point = {"ts": timestamp, **self._last_traffic}
                elif self.core.running:
                    totals = await self._stats_totals()
                    now = time.time()
                    if totals is not None:
                        if self._prev_stats:
                            dt = max(0.5, now - self._prev_stats[2])
                            up = max(0, int((totals[0] - self._prev_stats[0]) / dt))
                            down = max(0, int((totals[1] - self._prev_stats[1]) / dt))
                            self._last_traffic = {"up": up, "down": down}
                            timestamp = db.add_traffic(up, down)
                            self.traffic_point = {"ts": timestamp, **self._last_traffic}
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
                "--server", f"127.0.0.1:{config.API_PORT}",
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

    @property
    def can_probe(self) -> bool:
        return config.DEMO or (self.core.running and self.core.pid == self._probe_pid)

    @property
    def catalog_pending(self) -> int:
        return len(self._catalog_pending)

    def request_catalog(self, full: bool) -> None:
        if full:
            if not self._catalog_pending:
                self._catalog_pending.update(self._probe_tags())
        else:
            self._catalog_until = time.monotonic() + 25

    def on_core_stop(self) -> None:
        self._cancel_probes()
        self._catalog_pending.clear()
        self._catalog_until = 0.0
        self._last_traffic = {"up": 0, "down": 0}

    async def _active_health_loop(self) -> None:
        last_probe = 0.0
        route_started_at = 0.0
        while True:
            try:
                now = time.monotonic()
                changed = self.route_started_at != route_started_at
                separate_check = (config.DEMO or config.AUTO_SWITCH_INTERVAL > 30
                                  or db.get_setting("auto_switch", "1") != "1")
                if self.core.running and self.can_probe and self.selected and (
                    changed or (separate_check and now - last_probe >= 12)
                ):
                    route_started_at = self.route_started_at
                    last_probe = now
                    await self.probe_node(self.selected)
            except Exception as exc:
                db.add_event("error", f"Проверка выбранного узла: {exc}")
            await asyncio.sleep(1)

    def _probe_tags(self) -> list[str]:
        return db.list_node_tags() if config.DEMO else list(self._probe_ports)

    async def probe_node(self, tag: str) -> int | None:
        if not self.can_probe or (not config.DEMO and tag not in self._probe_ports):
            return None
        task = self._probes.get(tag)
        if task is None:
            task = self._probes[tag] = asyncio.create_task(self._record_probe(tag))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return None

    async def _record_probe(self, tag: str) -> int | None:
        try:
            if config.DEMO:
                delay = 40 + sum(tag.encode()) % 120
            else:
                delay = await self._probe(self._probe_ports[tag])
            if not self.can_probe:
                return None
            db.add_latency(tag, delay, delay is not None)
            return delay
        finally:
            if self._probes.get(tag) is asyncio.current_task():
                self._probes.pop(tag)

    async def probe_reserves(self, active: str) -> list[tuple[int, str]]:
        if not self.can_probe:
            return []
        latest = db.latency_latest()
        now = time.time()
        eligible = []
        for tag in self._probe_tags():
            if tag == active:
                continue
            row = latest.get(tag, {})
            timestamp = row.get("ts", 0)
            delay = row.get("delay_ms")
            if delay is not None and row.get("ok") and now - timestamp <= LATENCY_MAX_AGE:
                eligible.append((0, delay, tag))
            elif now - timestamp >= RESERVE_INTERVAL:
                eligible.append((1, timestamp, tag))
        tags = [tag for _, _, tag in sorted(eligible)[:RESERVE_COUNT]]
        delays = await asyncio.gather(*(self.probe_node(tag) for tag in tags))
        return sorted((delay, tag) for delay, tag in zip(delays, tags) if delay is not None)

    async def _reserve_loop(self) -> None:
        await asyncio.sleep(2)
        while True:
            interval = 5
            try:
                if not config.DEMO and self.can_probe and self.selected and db.get_setting("auto_switch", "1") == "1":
                    await self.probe_reserves(self.selected)
                    interval = RESERVE_INTERVAL
            except Exception as exc:
                db.add_event("error", f"reserve: {exc}")
            await asyncio.sleep(interval)

    async def _catalog_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self._catalog_batch()
            except Exception as exc:
                db.add_event("error", f"latency: {exc}")

    async def _catalog_batch(self) -> None:
        if not self.can_probe:
            return
        manual = bool(self._catalog_pending)
        now = time.monotonic()
        if manual:
            available = self._probe_tags()
            self._catalog_pending.intersection_update(available)
            tags = [tag for tag in available if tag in self._catalog_pending][:CATALOG_BATCH]
        elif self._catalog_next_batch <= now < self._catalog_until:
            latest = db.latency_latest()
            cutoff = time.time() - LATENCY_MAX_AGE
            timestamps = [(latest.get(tag, {}).get("ts", 0), tag) for tag in self._probe_tags()]
            tags = [tag for timestamp, tag in sorted(timestamps) if timestamp <= cutoff][:CATALOG_BATCH]
            self._catalog_next_batch = now + CATALOG_INTERVAL
        else:
            return
        pid = self._probe_pid
        await asyncio.gather(*(self.probe_node(tag) for tag in tags))
        if manual and self.can_probe and self._probe_pid == pid:
            self._catalog_pending.difference_update(tags)

    async def diagnose_route(self) -> dict:
        if config.DEMO or not self.core.running:
            return {"primary": None, "secondary": None, "status": "skipped"}
        pid, selected = self.core.pid, self.selected
        primary = await self._probe(config.SOCKS_PORT)
        secondary = None if primary is not None else await self._probe(
            config.SOCKS_PORT, "https://www.cloudflare.com/cdn-cgi/trace", 200,
        )
        if pid != self.core.pid or selected != self.selected:
            return {"primary": None, "secondary": None, "status": "changed"}
        return {
            "primary": primary, "secondary": secondary,
            "status": "ok" if primary is not None else "partial" if secondary is not None else "failed",
        }

    async def _probe(
        self, port: int, url: str = "https://www.gstatic.com/generate_204", expected: int = 204,
    ) -> int | None:
        try:
            async with httpx.AsyncClient(
                proxy=f"socks5h://127.0.0.1:{port}", trust_env=False, verify=self._probe_tls,
            ) as client:
                started = time.monotonic()
                async with asyncio.timeout(5), client.stream("GET", url) as response:
                    if response.status_code == expected:
                        return int((time.monotonic() - started) * 1000)
        except (httpx.RequestError, TimeoutError):
            return None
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
