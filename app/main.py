import asyncio
import random
import time
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, pac, tun
from .collector import Collector, _DEMO_TAGS
from .connection import Connection, ConnectionError
from .core import Core
from .discovery import Discovery
from .monitoring import monitoring_router
from .subscriptions import fetch_subscription, is_remote_url
from .supervisor import Supervisor, auto_switch_enabled


class SubIn(BaseModel):
    url: str
    name: str = ""


class SubEnabledIn(BaseModel):
    enabled: bool


class SelectIn(BaseModel):
    tag: str


class SettingsIn(BaseModel):
    auto_switch: bool | None = None


class ModeIn(BaseModel):
    mode: Literal["proxy", "tun"]


core = Core()
collector = Collector(core)
discovery = Discovery()

connection = Connection(core, collector)
supervisor = Supervisor(connection)
_core_lock = connection.lock


def _mask_url(url: str) -> str:
    if not is_remote_url(url):
        return "локальный конфиг"
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return "…"
    if not host:
        return "…"
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}/…"


async def _start_core(tag: str | None = None) -> dict:
    async with _core_lock:
        try:
            return await connection.start_core(tag)
        except ConnectionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    try:
        await asyncio.to_thread(db.prune, None, True)
    except Exception as exc:
        db.add_event("warn", f"prune при старте: {exc}")
    if config.DEMO:
        _seed_demo()

    # восстановить выбранный узел
    saved = db.get_setting("selected_tag", "")
    tags = db.list_node_tags()
    if saved and saved in tags:
        collector.selected = saved
    elif tags:
        collector.selected = tags[0]

    adopted = await core.adopt()
    if adopted:
        collector.on_core_start(tags)
        if collector.selected not in tags and tags:
            collector.selected = tags[0]
    elif (
        not config.DEMO
        and db.get_setting("core_wanted", "0") == "1"
        and tags
    ):
        try:
            async with _core_lock:
                await connection.start_core(mark_wanted=False)
        except Exception as exc:
            db.add_event("error", f"автозапуск ядра: {exc}")

    if not config.DEMO:
        tun.start_log_tailer(at_end=True)
    if (
        not config.DEMO
        and db.get_setting("tun_wanted", "0") == "1"
        and core.running
        and tun.is_installed()
    ):
        try:
            st = await tun.status(force=True)
            if not st.get("running"):
                await connection.set_mode("tun")
        except Exception as exc:
            db.add_event("error", f"автозапуск TUN: {exc}")

    await collector.start()
    await discovery.start()
    watchdog = asyncio.create_task(supervisor.watchdog())
    auto_switch = asyncio.create_task(supervisor.auto_switch())
    pruner = asyncio.create_task(supervisor.prune())
    try:
        yield
    finally:
        for t in (watchdog, auto_switch, pruner):
            t.cancel()
        await asyncio.gather(watchdog, auto_switch, pruner, return_exceptions=True)
        await discovery.stop()
        await collector.stop()
        await tun.stop_log_tailer()
        # ВАЖНО: Xray и TUN при остановке панели не останавливаем —
        # прокси и VPN должны продолжать работать. Остановка — только кнопкой.


app = FastAPI(title="ProxyHub", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
app.include_router(monitoring_router(connection, discovery))


@app.exception_handler(ConnectionError)
async def connection_error(request: Request, exc: ConnectionError):
    return JSONResponse({"detail": str(exc)}, status_code=exc.status)


@app.middleware("http")
async def cache_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if not config.PASSWORD:
        return await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/") or path in ("/pac", "/wpad.dat"):
        return await call_next(request)
    if request.headers.get("x-proxyhub-password") == config.PASSWORD:
        return await call_next(request)
    return JSONResponse({"detail": "требуется пароль панели"}, status_code=401)


@app.get("/")
async def index():
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/api/settings")
async def get_settings():
    return {
        "auto_switch": auto_switch_enabled(),
        "core_wanted": db.get_setting("core_wanted", "0") == "1",
        "tun_wanted": db.get_setting("tun_wanted", "0") == "1",
    }


@app.post("/api/settings")
async def set_settings(body: SettingsIn):
    if body.auto_switch is not None:
        db.set_setting("auto_switch", "1" if body.auto_switch else "0")
        db.add_event("info", f"автопереключение узлов: {'вкл' if body.auto_switch else 'выкл'}")
    return {
        "auto_switch": auto_switch_enabled(),
        "core_wanted": db.get_setting("core_wanted", "0") == "1",
        "tun_wanted": db.get_setting("tun_wanted", "0") == "1",
    }


@app.get("/api/subs")
async def subs():
    out = []
    for s in db.list_subs():
        out.append({
            "id": s["id"],
            "name": s["name"],
            "url_masked": _mask_url(s["url"]),
            "updated_at": s["updated_at"],
            "node_count": s["node_count"],
            "enabled": bool(s["enabled"]),
        })
    return out


@app.post("/api/subs")
async def add_sub(body: SubIn):
    url = body.url.strip()
    if not url:
        raise HTTPException(400, "пустой URL")
    if config.DEMO and is_remote_url(url):
        raise HTTPException(400, "Демо не загружает подписки из сети")
    name = body.name.strip()
    try:
        nodes = await asyncio.to_thread(fetch_subscription, url)
    except Exception as exc:
        db.add_event("error", "Не удалось добавить подписку")
        raise HTTPException(400, "Не удалось загрузить подписку. Проверьте адрес или формат конфигурации.") from exc
    if not name:
        if is_remote_url(url):
            name = urlsplit(url).hostname or "Подписка"
        else:
            name = (nodes[0].get("tag") or "").strip() if nodes else ""
            name = name[:80] or "локальный конфиг"
    async with _core_lock:
        sub_id = db.upsert_sub(url, name)
        db.replace_nodes(sub_id, nodes)
        warning = await connection.catalog_changed_locked()
    db.add_event("info", f"подписка {name}: загружено узлов — {len(nodes)}")
    return {"id": sub_id, "nodes": len(nodes), "warning": warning}


@app.post("/api/subs/{sub_id}/refresh")
async def refresh_sub(sub_id: int):
    rows = [s for s in db.list_subs() if s["id"] == sub_id]
    if not rows:
        raise HTTPException(404, "подписка не найдена")
    sub = rows[0]
    if config.DEMO and is_remote_url(sub["url"]):
        raise HTTPException(400, "Демо не загружает подписки из сети")
    try:
        nodes = await asyncio.to_thread(fetch_subscription, sub["url"])
    except Exception as exc:
        db.add_event("error", "Не удалось обновить подписку")
        raise HTTPException(400, "Не удалось обновить подписку. Проверьте адрес или доступность провайдера.") from exc
    async with _core_lock:
        if not db.sub_exists(sub_id):
            raise HTTPException(404, "подписка не найдена")
        db.replace_nodes(sub_id, nodes)
        warning = await connection.catalog_changed_locked() if sub["enabled"] else None
    db.add_event("info", f"подписка {sub['name']}: обновлено, узлов — {len(nodes)}")
    return {"nodes": len(nodes), "warning": warning}


@app.post("/api/subs/{sub_id}/enabled")
async def sub_enabled(sub_id: int, body: SubEnabledIn):
    async with _core_lock:
        rows = [s for s in db.list_subs() if s["id"] == sub_id]
        if not rows:
            raise HTTPException(404, "подписка не найдена")
        sub = rows[0]
        if bool(sub["enabled"]) == body.enabled:
            return {"ok": True, "enabled": body.enabled, "warning": None}
        if not body.enabled and not db.query(
            """SELECT 1 FROM nodes JOIN subs ON subs.id = nodes.sub_id
            WHERE subs.id != ? AND subs.enabled = 1 LIMIT 1""",
            (sub_id,),
        ):
            await connection.stop_locked()
        db.set_sub_enabled(sub_id, body.enabled)
        warning = await connection.catalog_changed_locked()
    db.add_event("info", f"подписка {sub['name']}: {'включена' if body.enabled else 'отключена'}")
    return {"ok": True, "enabled": body.enabled, "warning": warning}


@app.delete("/api/subs/{sub_id}")
async def del_sub(sub_id: int):
    async with _core_lock:
        if not db.sub_exists(sub_id):
            return {"ok": True}
        if not db.query(
            """SELECT 1 FROM nodes JOIN subs ON subs.id = nodes.sub_id
            WHERE subs.id != ? AND subs.enabled = 1 LIMIT 1""",
            (sub_id,),
        ):
            await connection.stop_locked()
        db.delete_sub(sub_id)
        warning = await connection.catalog_changed_locked()
    return {"ok": True, "warning": warning}


@app.post("/api/core/start")
async def core_start():
    return await _start_core()


@app.post("/api/core/stop")
@app.post("/api/connection/stop")
async def core_stop():
    return await connection.stop()


@app.post("/api/core/select")
async def core_select(body: SelectIn):
    result = await connection.select(body.tag)
    db.add_event("info", f"выбран узел: {body.tag}")
    return result


@app.post("/api/connection/start")
async def connection_start(body: ModeIn):
    return await connection.start(body.mode)


@app.post("/api/connection/mode")
async def connection_mode(body: ModeIn):
    return await connection.set_mode(body.mode)


@app.get("/api/tun")
async def tun_state():
    return await tun.status(force=True)


@app.post("/api/tun/start")
async def tun_start():
    return (await connection.set_mode("tun"))["tun"]


@app.post("/api/tun/stop")
async def tun_stop():
    async with _core_lock:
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
        headers={
            "Content-Disposition": f'attachment; filename="proxyhub-{mode}.pac"',
            "Cache-Control": "no-cache",
        },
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
    try:
        resolved_host = pac.proxy_host(host)
        text = pac.build_pac(mode, host)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    lan_ip = pac.lan_ip()
    parameters = urlencode({"mode": mode, **({"host": resolved_host} if host else {})})
    wpad_query = f"?{parameters}" if host or mode != "all" else ""
    return {
        "mode": mode,
        "host": resolved_host,
        "lan_ip": lan_ip,
        "http_port": config.HTTP_PORT,
        "socks_port": config.SOCKS_PORT,
        "web_port": config.WEB_PORT,
        "modes": list(pac.PAC_MODES),
        "text": text,
        "lan_url": f"http://{resolved_host}:{config.WEB_PORT}/pac?{parameters}",
        "mdns_host": discovery.HOST,
        "mdns_url": f"http://{discovery.HOST}:{config.WEB_PORT}/pac?{parameters}",
        "wpad_urls": [
            f"http://{discovery.HOST}:{config.WEB_PORT}/wpad.dat{wpad_query}",
            f"http://{lan_ip}:{config.WEB_PORT}/wpad.dat{wpad_query}",
        ],
        "mdns": discovery.status(),
    }


def _seed_demo() -> None:
    if db.list_subs():
        return
    sub_id = db.upsert_sub("demo://local", "Демо-подписка")
    nodes = []
    for i, tag in enumerate(_DEMO_TAGS):
        ob = {"tag": tag, "type": "direct"}
        nodes.append({"tag": tag, "protocol": "demo", "server": f"demo{i}.local", "port": 443, "outbound": ob})
    db.replace_nodes(sub_id, nodes)
    for tag in _DEMO_TAGS:
        db.add_latency(tag, 40 + sum(tag.encode()) % 120, True)
    rng = random.Random(9)
    now = time.time()
    db.executemany(
        "INSERT INTO traffic(ts, up, down) VALUES (?, ?, ?)",
        [(now - 6 * offset, rng.randint(8_000, 90_000),
          int((1 + rng.betavariate(2, 6) * 11) * 95_000)) for offset in range(299, 0, -1)],
    )
    db.add_event("info", "демо-режим: созданы тестовые узлы")
