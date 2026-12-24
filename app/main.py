import asyncio
import json
import random
import time
from contextlib import asynccontextmanager
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import about, bootstrap, config, db, installation, pac, tun, updates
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


class UpdateCheckIn(BaseModel):
    manual: bool = False


class SettingsIn(BaseModel):
    updates_enabled: bool | None = None
    auto_switch: bool | None = None


class ModeIn(BaseModel):
    mode: Literal["proxy", "tun"]


class LanIn(BaseModel):
    enabled: bool
    password: str | None = None


core = Core()
collector = Collector(core)
discovery = Discovery(lambda: (
    _running_web_host() not in ("127.0.0.1", "localhost", "::1") and _running_proxy_lan() is True
))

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
    existing_installation = config.DB_PATH.is_file()
    db.init()
    if not db.get_setting("proxy_lan"):
        db.set_setting("proxy_lan", "pending" if existing_installation and not config.DEMO else "0")
    if not config.PASSWORD:
        try:
            saved_password = json.loads((config.CONFIG_DIR / "config.json").read_text(encoding="utf-8")).get("proxyhub_password")
        except (OSError, ValueError):
            saved_password = None
        if saved_password:
            config.PASSWORD = str(saved_password)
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
    path = request.url.path
    if path == "/" or path.startswith("/static/") or path in ("/pac", "/wpad.dat", "/api/shutdown"):
        return await call_next(request)
    peer = None
    if request.client:
        try:
            peer = ip_address(request.client.host)
            peer = getattr(peer, "ipv4_mapped", None) or peer
        except ValueError:
            pass
    if not config.PASSWORD:
        if peer is not None and not peer.is_loopback:
            return JSONResponse({"detail": "Задайте пароль панели на компьютере с ProxyHub"}, status_code=403)
        return await call_next(request)
    if path == "/api/install/status" and (peer is None or peer.is_loopback):
        return await call_next(request)
    if request.headers.get("x-proxyhub-password") == config.PASSWORD:
        return await call_next(request)
    return JSONResponse({"detail": "требуется пароль панели"}, status_code=401)


@app.post("/api/shutdown")
async def shutdown(request: Request):
    """Остановить процесс панели (для `proxyhub stop`). Нужен токен из каталога конфигурации."""
    supplied = request.headers.get("x-proxyhub-token", "")
    try:
        expected = (config.CONFIG_DIR / "shutdown.token").read_text(encoding="utf-8").strip()
    except OSError:
        expected = ""
    import hmac
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(403, "нет доступа")
    server = getattr(app.state, "server", None)
    if server is not None:
        server.should_exit = True
    else:
        import os as _os
        import signal as _signal
        import threading as _threading
        _threading.Timer(0.1, lambda: _os.kill(_os.getpid(), _signal.SIGTERM)).start()
    return {"ok": True}


@app.get("/")
async def index():
    return FileResponse(config.STATIC_DIR / "index.html")


def _running_web_host() -> str:
    server = getattr(app.state, "server", None)
    return server.config.host if server is not None else config.LISTEN_HOST


def _web_host() -> str:
    return db.get_setting("web_host", config.LISTEN_HOST)


def _running_proxy_lan() -> bool | None:
    if config.DEMO or not core.running:
        return None
    try:
        inbounds = json.loads(config.CORE_CONFIG.read_text(encoding="utf-8"))["inbounds"]
        listeners = {item["tag"]: item.get("listen") for item in inbounds}
        return any(listeners[tag] not in ("127.0.0.1", "::1") for tag in ("http-in", "socks-in"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _settings_payload() -> dict:
    proxy_lan = db.get_setting("proxy_lan")
    running_proxy_lan = _running_proxy_lan()
    return {
        "proxy_lan": proxy_lan == "1",
        "proxy_lan_prompt": proxy_lan == "pending",
        "proxy_lan_running": running_proxy_lan,
        "proxy_lan_restart_required": core.running and (
            running_proxy_lan is None or running_proxy_lan != (proxy_lan == "1")
        ),
        "auto_switch": auto_switch_enabled(),
        "core_wanted": db.get_setting("core_wanted", "0") == "1",
        "tun_wanted": db.get_setting("tun_wanted", "0") == "1",
        "web_host": _web_host(),
        "web_restart_required": _running_web_host() != _web_host(),
        "web_lan_running": _running_web_host() not in ("127.0.0.1", "localhost", "::1"),
        "lan_access": _web_host() not in ("127.0.0.1", "localhost", "::1"),
        "password_required": bool(config.PASSWORD),
    }


@app.get("/api/settings")
async def get_settings():
    return _settings_payload()


@app.post("/api/settings/lan")
async def set_lan_access(body: LanIn):
    password = (body.password or "").strip()
    if body.enabled and not (config.PASSWORD or password):
        raise HTTPException(400, "Для доступа из локальной сети задайте пароль панели")
    if password and len(password) < 4:
        raise HTTPException(400, "Пароль должен быть не короче 4 символов")
    updates: dict = {"proxyhub_web_host": "0.0.0.0" if body.enabled else "127.0.0.1"}
    if password:
        updates["proxyhub_password"] = password
    config.save_config(updates)
    db.set_setting("web_host", "0.0.0.0" if body.enabled else "127.0.0.1")
    if password:
        config.PASSWORD = password
    db.add_event("info", f"доступ из локальной сети: {'включён' if body.enabled else 'выключен'} (требуется перезапуск панели)")
    return {"ok": True, "restart_required": True, **_settings_payload()}


@app.post("/api/settings/proxy-lan")
async def set_proxy_lan(body: LanIn):
    async with _core_lock:
        db.set_setting("proxy_lan", "1" if body.enabled else "0")
    return _settings_payload()


@app.post("/api/settings")
async def set_settings(body: SettingsIn):
    if body.updates_enabled is not None:
        db.set_setting("updates_enabled", "1" if body.updates_enabled else "0")
    if body.auto_switch is not None:
        db.set_setting("auto_switch", "1" if body.auto_switch else "0")
        db.add_event("info", f"автопереключение узлов: {'вкл' if body.auto_switch else 'выкл'}")
    return _settings_payload()


@app.get("/api/updates")
async def update_status():
    return updates.state()


@app.post("/api/updates/check")
async def check_updates(body: UpdateCheckIn):
    return await updates.check(manual=body.manual)


@app.get("/api/about")
async def about_information():
    information = await asyncio.to_thread(about.information)
    tun_state = await tun.status()
    information["core_running"] = core.running
    information["tun_running"] = tun_state["running"]
    return information


@app.post("/api/diagnostics/connection")
async def diagnose_connection():
    mode = "tun" if db.get_setting("tun_wanted", "0") == "1" else "proxy"
    tun_state, route = await asyncio.gather(tun.status(), collector.diagnose_route())
    return {
        "demo": config.DEMO,
        "core_running": core.running,
        "node_selected": collector.selected in db.list_node_tags(),
        "mode": mode,
        "tun_running": tun_state["running"],
        "route": route,
    }


@app.get("/api/install/status")
async def install_status():
    data = installation.integrity()
    data["busy"] = _install_state["busy"]
    data["progress"] = _install_state["progress"]
    data["message"] = _install_state["message"]
    data["error"] = _install_state["error"]
    return data


_install_state: dict = {"busy": False, "progress": None, "message": "", "error": ""}


class CoresIn(BaseModel):
    directory: str | None = None


async def _run_core_install(directory: str | None = None) -> None:
    _install_state.update({"busy": True, "progress": None, "message": "Скачиваем ядра…", "error": ""})

    def progress(done: int, total: int | None) -> None:
        _install_state["progress"] = {"done": done, "total": total}

    try:
        if directory:
            copied = await asyncio.to_thread(bootstrap.install_from_dir, directory)
            _install_state["message"] = "Скопированы файлы: " + ", ".join(copied) if copied else "Файлы ядер не найдены"
        else:
            await asyncio.to_thread(bootstrap.install_cores, progress=progress)
            _install_state["message"] = "Ядра готовы"
        if not bootstrap.cores_ready() and not directory:
            _install_state["error"] = "После загрузки ядра не прошли проверку"
        db.add_event("info", f"установка ядер: {_install_state['message']}")
    except Exception as exc:
        _install_state["error"] = str(exc)
        _install_state["message"] = "Не удалось установить ядра"
        db.add_event("error", f"установка ядер: {exc}")
    finally:
        _install_state["busy"] = False
        _install_state["progress"] = None


@app.post("/api/install/cores/install")
async def install_cores(directory: str | None = None):
    directory = directory.strip() if directory else None
    if config.DEMO:
        raise HTTPException(400, "Демо-режим не скачивает ядра")
    if _install_state["busy"]:
        raise HTTPException(409, "Установка уже идёт")
    asyncio.create_task(_run_core_install(directory))
    return {"ok": True, "started": True}


@app.post("/api/install/cores/copy")
async def install_cores_from_dir(body: CoresIn):
    return await _install_cores_sync(body.directory)


async def _install_cores_sync(directory: str | None):
    if not directory:
        raise HTTPException(400, "Укажите каталог с файлами ядер")
    if _install_state["busy"]:
        raise HTTPException(409, "Установка уже идёт")
    await _run_core_install(directory)
    if _install_state["error"]:
        raise HTTPException(400, _install_state["error"])
    return {"ok": True, "message": _install_state["message"]}


@app.post("/api/install/tun")
async def install_tun():
    if config.DEMO:
        raise HTTPException(400, "Демо-режим не настраивает TUN")
    result = await asyncio.to_thread(installation.setup_tun)
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or result.get("message") or "Не удалось настроить TUN")
    tun._status_cache["ts"] = 0.0
    return result


@app.post("/api/install/shortcuts")
async def install_shortcuts():
    result = await asyncio.to_thread(installation.setup_shortcuts)
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "Не удалось создать ярлык")
    return result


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
        "lan_panel": _running_web_host() not in ("127.0.0.1", "localhost", "::1"),
        "lan_proxy": _running_proxy_lan(),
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
