import time

from fastapi import APIRouter, HTTPException

from . import config, db, pac, tun
from .collector import LATENCY_MAX_AGE
from .connection import Connection
from .discovery import Discovery
from .supervisor import auto_switch_enabled


def monitoring_router(connection: Connection, discovery: Discovery) -> APIRouter:
    router = APIRouter(prefix="/api")
    core, collector = connection.core, connection.collector
    started_at = time.time()

    @router.get("/state")
    async def state():
        tun_state = await tun.status()
        return {
            "core_running": core.running,
            "core_bin": config.CORE_BIN,
            "demo": config.DEMO,
            **db.catalog_counts(),
            "selected": collector.selected,
            "socks_port": config.SOCKS_PORT,
            "http_port": config.HTTP_PORT,
            "api_port": config.API_PORT,
            "traffic": collector._last_traffic,
            "tun": tun_state,
            "discovery": discovery.status(),
            "auto_switch": auto_switch_enabled(),
            "auth_required": bool(config.PASSWORD),
            "uptime": int(time.time() - started_at),
        }


    @router.get("/dashboard")
    async def dashboard():
        snapshot = await state()
        catalog = _catalog()
        selected = snapshot["selected"]
        sample = next((node for node in catalog["nodes"] if node["tag"] == selected), None)
        alternatives = sorted(
            (node for node in catalog["nodes"] if node["tag"] != selected and node["ok"] is True),
            key=lambda node: (node["delay_ms"], node["tag"]),
        )
        snapshot.update(
            alternatives=alternatives[:3],
            health=connection.health(sample),
            failover=connection.last_failover,
            core_wanted=db.get_setting("core_wanted", "0") == "1",
            tun_wanted=db.get_setting("tun_wanted", "0") == "1",
            traffic_point=collector.traffic_point,
        )
        return snapshot


    @router.get("/services")
    async def services():
        nodes = db.node_summaries()
        tags = [n["tag"] for n in nodes]
        selected_tag = collector.selected if collector.selected in tags else db.get_setting("selected_tag", "")
        selected = next((n for n in nodes if n["tag"] == selected_tag), None)
        sample = selected or {}
        fresh = (sample.get("measured_at") or 0) > time.time() - LATENCY_MAX_AGE
        tun_state = await tun.status()
        return {
            "demo": config.DEMO,
            "panel": {
                "web_port": config.WEB_PORT,
                "uptime": int(time.time() - started_at),
                "auth": bool(config.PASSWORD),
                "auto_switch": auto_switch_enabled(),
                "data_dir": str(config.DATA_DIR),
                "db": str(config.DB_PATH),
            },
            "core": {
                "running": core.running,
                "pid": core.pid,
                "binary": config.CORE_BIN,
                "config": str(config.CORE_CONFIG),
                "log": str(config.CORE_LOG),
                "socks_port": config.SOCKS_PORT,
                "http_port": config.HTTP_PORT,
                "api_port": config.API_PORT,
                "probe_base": config.PROBE_BASE,
                "probe_count": len(nodes),
                "wanted": db.get_setting("core_wanted", "0") == "1",
            },
            "tun": {
                **tun_state,
                "config": str(config.TUN_CONFIG),
                "log": str(config.TUN_LOG),
                "iface": "proxyhub0",
                "service": config.TUN_SERVICE,
                "wanted": db.get_setting("tun_wanted", "0") == "1",
                "log_max_mb": config.TUN_LOG_MAX_MB,
            },
            "discovery": {**discovery.status(), "web_port": config.WEB_PORT},
            "selected": {
                "tag": selected_tag,
                "protocol": selected["protocol"] if selected else "",
                "server": selected["server"] if selected else "",
                "port": selected["port"] if selected else None,
                "delay_ms": sample.get("delay_ms") if fresh else None,
                "ok": bool(sample.get("ok")) if fresh else None,
            },
            "nodes": len(nodes),
            "subs": db.catalog_counts()["subs"],
            "lan_ip": pac.lan_ip(),
        }


    def _catalog():
        cutoff = time.time() - LATENCY_MAX_AGE
        nodes = []
        for item in db.node_summaries():
            measured_at = item["measured_at"]
            fresh = measured_at is not None and measured_at > cutoff
            item["delay_ms"] = item["delay_ms"] if fresh else None
            item["ok"] = bool(item["ok"]) if fresh else None
            nodes.append(item)
        return {
            "nodes": nodes,
            "selected": collector.selected,
            "auto_switch": auto_switch_enabled(),
            "can_probe": collector.can_probe,
            "catalog_pending": collector.catalog_pending,
        }


    @router.get("/nodes")
    async def nodes():
        return _catalog()


    @router.get("/traffic")
    async def traffic(minutes: int = 30):
        return db.bounded_traffic_series(max(1, min(minutes, 1440)) * 60)


    @router.get("/overview")
    async def overview(minutes: int = 30):
        return {**_catalog(), "traffic": db.traffic_series(max(1, min(minutes, 1440)) * 60)}


    @router.post("/nodes/probe")
    async def probe_nodes(full: bool = False):
        if not collector.can_probe:
            if full:
                raise HTTPException(409, "Сначала запустите прокси")
        else:
            collector.request_catalog(full)
        return {"pending": collector.catalog_pending}


    @router.get("/connections")
    async def connections(limit: int = 100):
        return db.list_connections(max(1, min(limit, 1000)))


    @router.get("/logs")
    async def logs(limit: int = 200, level: str | None = None):
        return db.list_events(max(1, min(limit, 1000)), level)


    @router.delete("/logs")
    async def clear_logs():
        db.execute("DELETE FROM events")
        return {"ok": True}


    @router.get("/nodes/{tag:path}/history")
    async def node_history(tag: str, minutes: int = 60):
        return db.latency_history(tag, max(1, min(minutes, 7 * 24 * 60)) * 60)

    return router
