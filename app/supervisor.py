import asyncio
import time

from . import config, db, tun
from .connection import Connection, ConnectionError


def auto_switch_enabled() -> bool:
    return db.get_setting("auto_switch", "1") == "1"


class Supervisor:
    def __init__(self, connection: Connection):
        self.connection = connection

    async def watchdog(self) -> None:
        """Следит за ядром: при падении останавливает TUN и перезапускает Xray."""
        failures = 0
        next_try = 0.0
        while True:
            await asyncio.sleep(2)
            try:
                if config.DEMO:
                    continue
                # штатный перезапуск ядра (выбор узла, обновление подписки) — не сбой
                if self.connection.lock.locked():
                    continue
                if db.get_setting("core_wanted", "0") != "1":
                    continue
                if not db.list_node_tags():
                    continue
                if self.connection.core.running:
                    failures = 0
                    continue

                now = time.monotonic()
                try:
                    async with self.connection.lock:
                        if self.connection.core.running or db.get_setting("core_wanted", "0") != "1":
                            continue
                        installed = tun.is_installed()
                        if installed and (await tun.status()).get("running"):
                            db.add_event("warn", "watchdog: xray не работает — выключаю TUN")
                            await tun.stop(quiet=True)
                        if now < next_try:
                            continue
                        await self.connection.start_core(mark_wanted=False)
                        failures = 0
                        next_try = 0.0
                        db.add_event("info", "watchdog: xray перезапущен")
                        if installed and db.get_setting("tun_wanted", "0") == "1":
                            try:
                                await self.connection._set_mode("tun")
                                db.add_event("info", "watchdog: TUN восстановлен")
                            except ConnectionError as exc:
                                db.add_event("error", f"watchdog: TUN не восстановлен: {exc}")
                except Exception as exc:
                    failures += 1
                    next_try = now + min(30, 2 ** min(failures, 4))
                    db.add_event("error", f"watchdog: не удалось перезапустить xray: {exc}")
                    continue

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                db.add_event("error", f"watchdog: {exc}")


    async def auto_switch(self) -> None:
        """Проверяет выбранный узел и при устойчивых сбоях переключает на лучший живой."""
        core, collector = self.connection.core, self.connection.collector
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
                if config.DEMO or not collector.can_probe or self.connection.lock.locked():
                    failures = 0
                    last_tag = ""
                    continue
                if not auto_switch_enabled():
                    failures = 0
                    last_tag = ""
                    continue
                tags = db.list_node_tags()
                if not tags:
                    continue
                tag = collector.selected
                if tag not in tags:
                    continue
                pid = core.pid
                if tag != last_tag or pid != last_pid:
                    failures = 0
                    last_tag = tag
                    last_pid = pid
                    retry_reserves_at = 0.0
                delay = await collector.probe_node(tag)
                if core.pid != pid or collector.selected != tag or not auto_switch_enabled():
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
                if core.pid != pid or collector.selected != tag or not auto_switch_enabled():
                    failures = 0
                    continue
                if not candidates:
                    db.add_event("warn", "автопереключение: нет других живых узлов")
                    retry_reserves_at = time.monotonic() + 30
                    continue
                best_delay, new_tag = candidates[0]
                async with self.connection.lock:
                    if core.pid != pid or collector.selected != tag or not auto_switch_enabled() or new_tag not in db.list_node_tags():
                        failures = 0
                        continue
                    db.add_event(
                        "warn",
                        f"автопереключение: {tag} → {new_tag} (задержка {best_delay} мс)",
                    )
                    try:
                        await self.connection.start_core(new_tag)
                        self.connection.last_failover = {"from": tag, "to": new_tag, "ts": time.time()}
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

    @staticmethod
    async def prune() -> None:
        while True:
            await asyncio.sleep(600)
            try:
                await asyncio.to_thread(db.prune)
            except Exception as exc:
                db.add_event("error", f"prune: {exc}")
