import asyncio
import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, pac, tun
from .collector import Collector, LATENCY_MAX_AGE, _DEMO_TAGS
from .core import Core, build_config
from .discovery import Discovery
from .subscriptions import fetch_subscription, is_remote_url


class SubIn(BaseModel):
    url: str
    name: str = ""


class SelectIn(BaseModel):
    tag: str


class SettingsIn(BaseModel):
    auto_switch: bool | None = None


core = Core()
collector = Collector(core)
discovery = Discovery()
STARTED = time.time()

_core_lock = asyncio.Lock()
_tun_lock = asyncio.Lock()
_subs_lock = asyncio.Lock()


def _auto_switch_enabled() -> bool:
    return db.get_setting("auto_switch", "1") == "1"


def _mask_url(url: str) -> str:
    if not is_remote_url(url):
        # локальный конфиг: показываем только схему и хост первой ссылки, если она есть
        first = (url or "").strip().splitlines()[0] if (url or "").strip() else ""
        if "://" not in first:
            return "локальный конфиг"
        try:
            p = urlsplit(first)
        except ValueError:
            return "локальный конфиг"
        host = p.hostname or ""
        if p.port:
            host = f"{host}:{p.port}"
        return f"{p.scheme}://{host}/…"
    try:
        p = urlsplit(url)
    except ValueError:
        return "…"
    host = p.hostname or ""
    if p.port:
        host = f"{host}:{p.port}"
    return f"{p.scheme}://{host}/…"


async def _start_core_impl(tag: str | None = None, mark_wanted: bool = True) -> dict:
    """Запуск Xray; вызывать под _core_lock."""
    nodes = db.list_nodes()
    if not nodes:
        raise RuntimeError("нет узлов — сначала добавьте подписку")
    if config.DEMO:
        return {"ok": True, "demo": True}
    tags = [n["tag"] for n in nodes]
    selected = tag if tag in tags else None
    if selected is None:
        if collector.selected in tags:
            selected = collector.selected
        elif db.get_setting("selected_tag", "") in tags:
            selected = db.get_setting("selected_tag", "")
        else:
            selected = tags[0]
    cfg = build_config(nodes, selected)
    result = await core.start(cfg)
    if not result.get("ok"):
        raise RuntimeError(result.get("error", "не удалось запустить ядро"))
    collector.selected = selected
    db.set_setting("selected_tag", selected)
    if mark_wanted:
        db.set_setting("core_wanted", "1")
    collector.on_core_start(tags)
    return result


async def _start_core(tag: str | None = None) -> dict:
    async with _core_lock:
        try:
            return await _start_core_impl(tag)
        except RuntimeError as exc:
            msg = str(exc)
            code = 400 if "нет узлов" in msg else 500
            raise HTTPException(code, msg) from exc


async def _watchdog_loop() -> None:
    """Следит за ядром: при падении останавливает TUN и перезапускает Xray."""
    failures = 0
    next_try = 0.0
    while True:
        await asyncio.sleep(2)
        try:
            if config.DEMO:
                continue
            # штатный перезапуск ядра (выбор узла, обновление подписки) — не сбой
            if _core_lock.locked() or _tun_lock.locked():
                continue
            if db.get_setting("core_wanted", "0") != "1":
                continue
            if not db.list_node_tags():
                continue
            if core.running:
                failures = 0
                continue

            now = time.monotonic()
            # без работающего ядра TUN только ломает сеть
            if tun.is_installed():
                try:
                    st = await tun.status()
                    if st.get("running"):
                        db.add_event("warn", "watchdog: xray не работает — выключаю TUN")
                        async with _tun_lock:
                            await tun.stop(quiet=True)
                except Exception as exc:
                    db.add_event("error", f"watchdog/TUN: {exc}")
            if now < next_try:
                continue

            restarted = False
            try:
                async with _core_lock:
                    if core.running:
                        continue
                    await _start_core_impl(mark_wanted=False)
                    restarted = True
                failures = 0
                next_try = 0.0
                db.add_event("info", "watchdog: xray перезапущен")
            except Exception as exc:
                failures += 1
                next_try = now + min(30, 2 ** min(failures, 4))
                db.add_event("error", f"watchdog: не удалось перезапустить xray: {exc}")
                continue

            if restarted and db.get_setting("tun_wanted", "0") == "1" and tun.is_installed():
                st = await tun.status(force=True)
                if not st.get("running"):
                    async with _tun_lock:
                        try:
                            await tun.start()
                            db.add_event("info", "watchdog: TUN восстановлен")
                        except RuntimeError as exc:
                            db.add_event("error", f"watchdog: TUN не восстановлен: {exc}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            db.add_event("error", f"watchdog: {exc}")


async def _auto_switch_loop() -> None:
    """Проверяет выбранный узел и при устойчивых сбоях переключает на лучший живой."""
    failures = 0
    last_tag = ""
    last_pid = None
    retry_reserves_at = 0.0
    while True:
        interval = config.AUTO_SWITCH_INTERVAL
        if 0 < failures < config.AUTO_SWITCH_FAILS:
            interval = min(2, interval)
        await asyncio.sleep(interval)
        try:
            if config.DEMO or not collector.can_probe or _core_lock.locked():
                failures = 0
                last_tag = ""
                continue
            if not _auto_switch_enabled():
                failures = 0
                last_tag = ""
                continue
            tags = db.list_node_tags()
            if not tags:
                continue
            tag = collector.selected
            if tag not in tags:
                tag = tags[0]
                collector.selected = tag
                db.set_setting("selected_tag", tag)
            pid = core.pid
            if tag != last_tag or pid != last_pid:
                failures = 0
                last_tag = tag
                last_pid = pid
                retry_reserves_at = 0.0
            delay = await collector.probe_node(tag)
            if core.pid != pid or collector.selected != tag or not _auto_switch_enabled():
                failures = 0
                continue
            if delay is not None:
                failures = 0
                retry_reserves_at = 0.0
                continue
            failures += 1
            if failures < config.AUTO_SWITCH_FAILS:
                db.add_event("warn", f"узел {tag}: нет ответа ({failures}/{config.AUTO_SWITCH_FAILS})")
                continue

            if time.monotonic() < retry_reserves_at:
                continue
            candidates = await collector.probe_reserves(tag)
            if core.pid != pid or collector.selected != tag or not _auto_switch_enabled():
                failures = 0
                continue
            if not candidates:
                db.add_event("warn", "автопереключение: нет других живых узлов")
                retry_reserves_at = time.monotonic() + 30
                continue
            best_delay, new_tag = candidates[0]
            async with _core_lock:
                if core.pid != pid or collector.selected != tag or not _auto_switch_enabled():
                    failures = 0
                    continue
                db.add_event(
                    "warn",
                    f"автопереключение: {tag} → {new_tag} (задержка {best_delay} мс)",
                )
                try:
                    await _start_core_impl(new_tag)
                except Exception as exc:
                    db.add_event("error", f"автопереключение не удалось: {exc}")
                    failures = 0
                    continue
            failures = 0
            last_tag = new_tag
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            db.add_event("error", f"auto-switch: {exc}")


async def _prune_loop() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            await asyncio.to_thread(db.prune)
        except Exception as exc:
            db.add_event("error", f"prune: {exc}")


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
                await _start_core_impl(mark_wanted=False)
        except Exception as exc:
            db.add_event("error", f"автозапуск ядра: {exc}")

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
                async with _tun_lock:
                    await tun.start()
        except Exception as exc:
            db.add_event("error", f"автозапуск TUN: {exc}")

    await collector.start()
    await discovery.start()
    watchdog = asyncio.create_task(_watchdog_loop())
    auto_switch = asyncio.create_task(_auto_switch_loop())
    pruner = asyncio.create_task(_prune_loop())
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


@app.get("/api/state")
async def state():
    tags = db.list_node_tags()
    return {
        "core_running": core.running,
        "core_bin": config.CORE_BIN,
        "demo": config.DEMO,
        "nodes": len(tags),
        "subs": len(db.list_subs()),
        "selected": collector.selected,
        "socks_port": config.SOCKS_PORT,
        "http_port": config.HTTP_PORT,
        "api_port": config.API_PORT,
        "traffic": collector._last_traffic,
        "tun": await tun.status(),
        "discovery": discovery.status(),
        "auto_switch": _auto_switch_enabled(),
        "auth_required": bool(config.PASSWORD),
        "uptime": int(time.time() - STARTED),
    }


@app.get("/api/services")
async def services():
    nodes = db.list_nodes()
    tags = [n["tag"] for n in nodes]
    selected_tag = collector.selected if collector.selected in tags else db.get_setting("selected_tag", "")
    selected = next((n for n in nodes if n["tag"] == selected_tag), None)
    lat = db.latency_latest().get(selected_tag, {}) if selected_tag else {}
    tun_state = await tun.status()
    return {
        "demo": config.DEMO,
        "panel": {
            "web_port": config.WEB_PORT,
            "uptime": int(time.time() - STARTED),
            "auth": bool(config.PASSWORD),
            "auto_switch": _auto_switch_enabled(),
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
            "delay_ms": lat.get("delay_ms"),
            "ok": bool(lat.get("ok", 0)),
        },
        "nodes": len(nodes),
        "subs": len(db.list_subs()),
        "lan_ip": pac.lan_ip(),
    }


@app.get("/api/overview")
async def overview(minutes: int = 30):
    minutes = max(1, min(minutes, 24 * 60))
    lat = db.latency_latest()
    cutoff = time.time() - LATENCY_MAX_AGE
    nodes = []
    for n in db.list_nodes():
        item = {k: n[k] for k in ("id", "tag", "protocol", "server", "port", "sub_id")}
        sample = lat.get(n["tag"], {})
        measured_at = sample.get("ts")
        fresh = measured_at is not None and measured_at > cutoff
        item["delay_ms"] = sample.get("delay_ms") if fresh else None
        item["ok"] = bool(sample.get("ok")) if fresh else None
        item["measured_at"] = measured_at
        nodes.append(item)
    return {
        "nodes": nodes,
        "traffic": db.traffic_series(minutes * 60),
        "selected": collector.selected,
        "auto_switch": _auto_switch_enabled(),
        "can_probe": collector.can_probe,
        "catalog_pending": collector.catalog_pending,
    }


@app.post("/api/nodes/probe")
async def probe_nodes(full: bool = False):
    if not collector.can_probe:
        if full:
            raise HTTPException(409, "Сначала запустите прокси")
    else:
        collector.request_catalog(full)
    return {"pending": collector.catalog_pending}


@app.get("/api/connections")
async def connections(limit: int = 100):
    return db.list_connections(max(1, min(limit, 1000)))


@app.get("/api/logs")
async def logs(limit: int = 200, level: str | None = None):
    return db.list_events(max(1, min(limit, 1000)), level)


@app.delete("/api/logs")
async def clear_logs():
    db.execute("DELETE FROM events")
    return {"ok": True}


@app.get("/api/settings")
async def get_settings():
    return {
        "auto_switch": _auto_switch_enabled(),
        "core_wanted": db.get_setting("core_wanted", "0") == "1",
        "tun_wanted": db.get_setting("tun_wanted", "0") == "1",
    }


@app.post("/api/settings")
async def set_settings(body: SettingsIn):
    if body.auto_switch is not None:
        db.set_setting("auto_switch", "1" if body.auto_switch else "0")
        db.add_event("info", f"автопереключение узлов: {'вкл' if body.auto_switch else 'выкл'}")
    return {
        "auto_switch": _auto_switch_enabled(),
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
        })
    return out


@app.post("/api/subs")
async def add_sub(body: SubIn):
    url = body.url.strip()
    if not url:
        raise HTTPException(400, "пустой URL")
    name = body.name.strip()
    try:
        nodes = await asyncio.to_thread(fetch_subscription, url)
    except Exception as exc:
        db.add_event("error", f"подписка {name or url[:60]}: {exc}")
        raise HTTPException(400, f"не удалось загрузить подписку: {exc}") from exc
    if not name:
        if is_remote_url(url):
            name = url.split("//")[-1].split("/")[0]
        else:
            name = (nodes[0].get("tag") or "").strip() if nodes else ""
            name = name[:80] or "локальный конфиг"
    async with _subs_lock:
        sub_id = db.upsert_sub(url, name)
        db.replace_nodes(sub_id, nodes)
    db.add_event("info", f"подписка {name}: загружено узлов — {len(nodes)}")
    if core.running and not config.DEMO or (db.get_setting("core_wanted", "0") == "1" and not config.DEMO):
        try:
            await _start_core()
        except HTTPException as exc:
            db.add_event("error", f"перезапуск ядра после добавления подписки: {exc.detail}")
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
    async with _subs_lock:
        db.replace_nodes(sub_id, nodes)
    db.add_event("info", f"подписка {sub['name']}: обновлено, узлов — {len(nodes)}")
    if core.running and not config.DEMO or (db.get_setting("core_wanted", "0") == "1" and not config.DEMO):
        try:
            await _start_core()
        except HTTPException as exc:
            db.add_event("error", f"перезапуск ядра после обновления подписки: {exc.detail}")
    return {"nodes": len(nodes)}


@app.delete("/api/subs/{sub_id}")
async def del_sub(sub_id: int):
    async with _subs_lock:
        db.delete_sub(sub_id)
    if core.running and not config.DEMO:
        if db.list_node_tags():
            try:
                await _start_core()
            except HTTPException as exc:
                db.add_event("error", f"перезапуск ядра после удаления подписки: {exc.detail}")
        else:
            async with _core_lock:
                async with _tun_lock:
                    await tun.stop(quiet=True)
                db.set_setting("core_wanted", "0")
                db.set_setting("tun_wanted", "0")
                await core.stop()
                collector.on_core_stop()
    return {"ok": True}


@app.post("/api/core/start")
async def core_start():
    return await _start_core()


@app.post("/api/core/stop")
async def core_stop():
    async with _core_lock:
        async with _tun_lock:
            await tun.stop(quiet=True)
        db.set_setting("core_wanted", "0")
        db.set_setting("tun_wanted", "0")
        await core.stop()
        collector.on_core_stop()
    return {"ok": True}


@app.post("/api/core/select")
async def core_select(body: SelectIn):
    async with _core_lock:
        tags = db.list_node_tags()
        if body.tag not in tags:
            raise HTTPException(404, "узел не найден")
        db.add_event("info", f"выбран узел: {body.tag}")
        if (core.running or config.DEMO) and not config.DEMO:
            try:
                await _start_core_impl(body.tag)
            except RuntimeError as exc:
                raise HTTPException(500, str(exc)) from exc
        else:
            collector.selected = body.tag
            db.set_setting("selected_tag", body.tag)
    return {"ok": True, "selected": collector.selected}


@app.get("/api/tun")
async def tun_state():
    return await tun.status(force=True)


@app.post("/api/tun/start")
async def tun_start():
    if config.DEMO:
        raise HTTPException(400, "в демо-режиме TUN недоступен")
    if not core.running:
        raise HTTPException(400, "сначала запустите ядро")
    async with _tun_lock:
        try:
            return await tun.start()
        except RuntimeError as exc:
            db.add_event("error", f"TUN: {exc}")
            raise HTTPException(500, str(exc)) from exc


@app.post("/api/tun/stop")
async def tun_stop():
    async with _tun_lock:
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
    minutes = max(1, min(minutes, 7 * 24 * 60))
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
