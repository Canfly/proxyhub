import asyncio
import time

from . import config, db, tun
from .core import build_config


class ConnectionError(RuntimeError):
    def __init__(self, message: str, status: int = 500):
        super().__init__(message)
        self.status = status


class Connection:
    def __init__(self, core, collector):
        self.core = core
        self.collector = collector
        self.lock = asyncio.Lock()
        self.last_failover = None

    async def start_core(self, tag=None, *, mark_wanted=True):
        nodes = db.list_nodes()
        if not nodes:
            raise ConnectionError("Сначала добавьте подписку с узлами", 400)
        tags = [node["tag"] for node in nodes]
        candidates = (tag, self.collector.selected, db.get_setting("selected_tag", ""), tags[0])
        selected = next(candidate for candidate in candidates if candidate in tags)
        result = await self.core.start(build_config(
            nodes, selected, proxy_lan=db.get_setting("proxy_lan") == "1",
        ))
        if not result.get("ok"):
            raise ConnectionError(result.get("error", "Не удалось запустить Xray"))
        self.collector.selected = selected
        db.set_setting("selected_tag", selected)
        if mark_wanted:
            db.set_setting("core_wanted", "1")
        self.collector.on_core_start(tags)
        self.last_failover = None
        return result

    async def start(self, mode):
        async with self.lock:
            if mode == "tun" and not config.DEMO and not tun.is_installed():
                raise ConnectionError("Сначала настройте TUN: sudo bash scripts/setup-tun.sh", 409)
            if not self.core.running:
                await self.start_core()
            return await self._set_mode(mode)

    async def set_mode(self, mode):
        async with self.lock:
            if not self.core.running:
                raise ConnectionError("Сначала запустите прокси", 409)
            return await self._set_mode(mode)

    async def _set_mode(self, mode):
        try:
            state = await tun.status(force=True)
            if mode == "tun" and not state["running"]:
                state = await tun.start()
            if mode == "proxy" and state["running"]:
                state = await tun.stop()
            if state["running"] != (mode == "tun"):
                raise RuntimeError("состояние TUN не изменилось")
        except RuntimeError as error:
            db.add_event("error", f"TUN: {error}")
            raise ConnectionError(f"Не удалось изменить режим TUN: {error}. Xray запущен.") from error
        db.set_setting("tun_wanted", "1" if mode == "tun" else "0")
        return {"ok": True, "tun": state}

    async def stop(self):
        async with self.lock:
            return await self.stop_locked()

    async def stop_locked(self):
        state = await tun.stop(quiet=True)
        if state["running"]:
            raise ConnectionError("Не удалось остановить TUN; Xray оставлен включённым")
        db.set_setting("core_wanted", "0")
        db.set_setting("tun_wanted", "0")
        await self.core.stop()
        self.collector.on_core_stop()
        self.last_failover = None
        return {"ok": True}

    async def select(self, tag):
        async with self.lock:
            if tag not in db.list_node_tags():
                raise ConnectionError("Узел не найден", 404)
            if tag != self.collector.selected:
                if self.core.running:
                    await self.start_core(tag)
                else:
                    self.collector.selected = tag
                    db.set_setting("selected_tag", tag)
            return {"ok": True, "selected": self.collector.selected}

    async def catalog_changed_locked(self):
        tags = db.list_node_tags()
        if tags and (self.core.running or db.get_setting("core_wanted", "0") == "1"):
            try:
                await self.start_core()
            except ConnectionError as error:
                db.add_event("error", f"Не удалось применить список узлов к Xray: {error}")
                return "Список узлов сохранён, но Xray не удалось перезапустить. Проверьте «Логи»."
        elif self.collector.selected not in tags:
            self.collector.selected = tags[0] if tags else ""
            db.set_setting("selected_tag", self.collector.selected)
        return None

    def health(self, sample):
        if not self.core.running or not sample or not self.collector.selected:
            return None
        timestamp = sample["measured_at"]
        if timestamp is None or timestamp < self.collector.route_started_at or time.time() - timestamp > 45:
            return None
        return {"ok": bool(sample["ok"]), "delay_ms": sample["delay_ms"], "ts": timestamp}
