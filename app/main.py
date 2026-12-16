import asyncio
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, pac, tun
from .collector import Collector, _DEMO_TAGS
from .core import Core, build_config
from .discovery import Discovery
from .subscriptions import fetch_subscription


class SubIn(BaseModel):
    url: str
    name: str = ""


class SelectIn(BaseModel):
    tag: str


class TunIn(BaseModel):
    mode: str = "all"


class PacIn(BaseModel):
    mode: str = "all"
    host: str = ""


core = Core()
collector = Collector(core)
discovery = Discovery()
STARTED = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    if config.DEMO:
        _seed_demo()
    await collector.start()
    await discovery.start()
    yield
    await discovery.stop()
    await collector.stop()
    await tun.stop(quiet=True)
    await core.stop()


app = FastAPI(title="ProxyHub", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/api/state")
async def state():
    nodes = db.list_nodes()
    return {
        "core_running": core.running,
        "core_bin": config.CORE_BIN,
        "demo": config.DEMO,
        "nodes": len(nodes),
        "subs": len(db.list_subs()),
        "selected": collector.selected,
        "socks_port": config.SOCKS_PORT,
        "http_port": config.HTTP_PORT,
        "api_port": config.API_PORT,
        "traffic": collector._last_traffic,
        "tun": await tun.status(),
        "discovery": discovery.status(),
        "uptime": int(time.time() - STARTED),
    }


@app.get("/api/overview")
async def overview(minutes: int = 30):
    lat = db.latency_latest()
    nodes = []
    for n in db.list_nodes():
        item = {k: n[k] for k in ("id", "tag", "protocol", "server", "port", "sub_id")}
        item["delay_ms"] = lat.get(n["tag"], {}).get("delay_ms")
        item["ok"] = bool(lat.get(n["tag"], {}).get("ok", 0))
        nodes.append(item)
    return {
        "nodes": nodes,
        "traffic": db.traffic_series(minutes * 60),
        "selected": collector.selected,
    }


@app.get("/api/connections")
async def connections(limit: int = 100):
    return db.list_connections(limit)


@app.get("/api/logs")
async def logs(limit: int = 200, level: str | None = None):
    return db.list_events(limit, level)


@app.delete("/api/logs")
async def clear_logs():
    db.execute("DELETE FROM events")
    return {"ok": True}


@app.get("/api/subs")
async def subs():
    return db.list_subs()


@app.post("/api/subs")
async def add_sub(body: SubIn):
    url = body.url.strip()
    if not url:
        raise HTTPException(400, "пустой URL")
    name = body.name.strip() or url.split("//")[-1].split("/")[0]
    try:
        nodes = await asyncio.to_thread(fetch_subscription, url)
    except Exception as exc:
        db.add_event("error", f"подписка {name}: {exc}")
        raise HTTPException(400, f"не удалось загрузить подписку: {exc}") from exc
    sub_id = db.upsert_sub(url, name)
    db.replace_nodes(sub_id, nodes)
    db.add_event("info", f"подписка {name}: загружено узлов — {len(nodes)}")
    if core.running and not config.DEMO:
        await _start_core()
    return {"id": sub_id, "nodes": len(nodes)}


@app.post("/api/subs/{sub_id}/refresh")
async def refresh_sub(sub_id: int):
    rows = [s for s in db.list_subs() if s["id"] == sub_id]
    if not rows:
        raise HTTPException(404, "подписка не найдена")
    sub = rows[0]
    try:
        nodes = await asyncio.to_thread(fetch_subscription, sub["url"])
    except Exception as exc:
        db.add_event("error", f"подписка {sub['name']}: {exc}")
        raise HTTPException(400, str(exc)) from exc
    db.replace_nodes(sub_id, nodes)
    db.add_event("info", f"подписка {sub['name']}: обновлено, узлов — {len(nodes)}")
    if core.running and not config.DEMO:
        await _start_core()
    return {"nodes": len(nodes)}


@app.delete("/api/subs/{sub_id}")
async def del_sub(sub_id: int):
    db.delete_sub(sub_id)
    return {"ok": True}


async def _start_core(tag: str | None = None) -> dict:
    nodes = db.list_nodes()
    if not nodes:
        raise HTTPException(400, "нет узлов — сначала добавьте подписку")
    if config.DEMO:
        return {"ok": True, "demo": True}
    tags = [n["tag"] for n in nodes]
    selected = tag if tag in tags else (collector.selected if collector.selected in tags else tags[0])
    cfg = build_config(nodes, selected)
    result = await core.start(cfg)
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "не удалось запустить ядро"))
    collector.selected = selected
    collector.on_core_start()
    return result


@app.post("/api/core/start")
async def core_start():
    return await _start_core()


@app.post("/api/core/stop")
async def core_stop():
    # без работающего ядра TUN только сломает сеть — выключаем его первым
    await tun.stop(quiet=True)
    await core.stop()
    return {"ok": True}


@app.post("/api/core/select")
async def core_select(body: SelectIn):
    tags = [n["tag"] for n in db.list_nodes()]
    if body.tag not in tags:
        raise HTTPException(404, "узел не найден")
    db.add_event("info", f"выбран узел: {body.tag}")
    if core.running or config.DEMO:
        await _start_core(body.tag)
    else:
        collector.selected = body.tag
    return {"ok": True, "selected": collector.selected}


@app.get("/api/tun")
async def tun_state():
    return await tun.status(force=True)


@app.post("/api/tun/start")
async def tun_start(body: TunIn):
    if config.DEMO:
        raise HTTPException(400, "в демо-режиме TUN недоступен")
    if not core.running:
        raise HTTPException(400, "сначала запустите ядро")
    try:
        return await tun.start(body.mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        db.add_event("error", f"TUN: {exc}")
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/tun/stop")
async def tun_stop():
    try:
        return await tun.stop()
    except RuntimeError as exc:
        db.add_event("error", f"TUN: {exc}")
        raise HTTPException(500, str(exc)) from exc


@app.get("/pac")
async def pac_file(mode: str = "all", host: str | None = None):
    """PAC-файл для других клиентов: /pac?mode=all или /pac?mode=telegram."""
    try:
        text = pac.build_pac(mode, host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return PlainTextResponse(
        text,
        media_type="application/x-ns-proxy-autoconfig",
        headers={"Content-Disposition": f'attachment; filename="proxyhub-{mode}.pac"'},
    )


@app.get("/wpad.dat")
async def wpad_file(mode: str = "all", host: str | None = None):
    """WPAD-файл для автообнаружения прокси (DHCP option 252 / wpad)."""
    try:
        text = pac.build_pac(mode, host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return PlainTextResponse(
        text,
        media_type="application/x-ns-proxy-autoconfig",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/pac")
async def pac_info(mode: str = "all", host: str | None = None):
    resolved_host = pac.proxy_host(host)
    lan_ip = pac.lan_ip()
    try:
        text = pac.build_pac(mode, host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "mode": mode,
        "host": resolved_host,
        "lan_ip": lan_ip,
        "http_port": config.HTTP_PORT,
        "socks_port": config.SOCKS_PORT,
        "web_port": config.WEB_PORT,
        "modes": list(pac.PAC_MODES),
        "text": text,
        "lan_url": f"http://{resolved_host}:{config.WEB_PORT}/pac?mode={mode}",
        "mdns_host": discovery.HOST,
        "mdns_url": f"http://{discovery.HOST}:{config.WEB_PORT}/pac?mode={mode}",
        "wpad_urls": [
            f"http://{discovery.HOST}:{config.WEB_PORT}/wpad.dat",
            f"http://{lan_ip}:{config.WEB_PORT}/wpad.dat",
        ],
        "mdns": discovery.status(),
    }


@app.get("/api/nodes/{tag}/history")
async def node_history(tag: str, minutes: int = 60):
    return db.latency_history(tag, minutes * 60)


def _seed_demo() -> None:
    if db.list_nodes():
        return
    sub_id = db.upsert_sub("demo://local", "Демо-подписка")
    nodes = []
    for i, tag in enumerate(_DEMO_TAGS):
        ob = {"tag": tag, "type": "direct"}
        nodes.append({"tag": tag, "protocol": "demo", "server": f"demo{i}.local", "port": 443, "outbound": ob})
    db.replace_nodes(sub_id, nodes)
    db.add_event("info", "демо-режим: созданы тестовые узлы")
