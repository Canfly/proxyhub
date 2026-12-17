import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from app import config, db, tun
from app.connection import Connection, ConnectionError
from app.supervisor import Supervisor


class FakeCore:
    pid = 123


class AutoSwitchTests(unittest.IsolatedAsyncioTestCase):
    async def test_switches_only_after_two_failures_and_a_live_reserve(self):
        checked = asyncio.Event()

        async def probes(tag):
            self.assertEqual(tag, "bad")
            self.assertEqual(collector.probe_node.await_count, 2)
            return [(120, "good"), (300, "slower")]

        async def start(tag):
            checked.set()

        collector = Mock()
        connection = Connection(FakeCore(), collector)
        with patch.object(config, "DEMO", False), \
             patch.object(config, "AUTO_SWITCH_INTERVAL", 0.01), \
             patch.object(config, "AUTO_SWITCH_FAILS", 2), \
             patch.object(connection, "start_core", side_effect=start) as switch, \
             patch.object(db, "list_node_tags", return_value=["bad", "good", "slower"]), \
             patch.object(db, "get_setting", return_value="1"), \
             patch.object(db, "add_event"):
            collector.selected = "bad"
            collector.can_probe = True
            collector.probe_node = AsyncMock(return_value=None)
            collector.probe_reserves = AsyncMock(side_effect=probes)
            task = asyncio.create_task(Supervisor(connection).auto_switch())
            try:
                await asyncio.wait_for(checked.wait(), 1)
                switch.assert_awaited_once_with("good")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class RouteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.core = Mock(running=False)
        self.core.stop = AsyncMock()
        self.collector = Mock(selected="node", route_started_at=time.time())
        self.connection = Connection(self.core, self.collector)

    async def test_tun_start_failure_keeps_xray_and_reports_failure(self):
        def start_core():
            self.core.running = True

        with patch.object(self.connection, "start_core", new_callable=AsyncMock, side_effect=start_core) as start, \
             patch.object(tun, "is_installed", return_value=True), \
             patch.object(tun, "status", return_value={"running": False}), \
             patch.object(tun, "start", side_effect=RuntimeError("нет прав")), \
             patch.object(db, "add_event"):
            with self.assertRaisesRegex(ConnectionError, "Xray запущен"):
                await self.connection.start("tun")
        start.assert_awaited_once()
        self.core.stop.assert_not_awaited()
        self.assertTrue(self.core.running)

    async def test_start_and_stop_are_serialized_and_stop_disables_tun_first(self):
        events = []
        entered = asyncio.Event()
        release = asyncio.Event()

        async def start_core():
            events.append("start xray")
            self.core.running = True
            entered.set()
            await release.wait()

        async def start_tun():
            events.append("start tun")
            return {"running": True}

        async def stop_tun(quiet):
            events.append("stop tun")
            return {"running": False}

        self.core.stop.side_effect = lambda: events.append("stop xray")
        with patch.object(self.connection, "start_core", side_effect=start_core), \
             patch.object(tun, "is_installed", return_value=True), \
             patch.object(tun, "status", return_value={"running": False}), \
             patch.object(tun, "start", side_effect=start_tun), \
             patch.object(tun, "stop", side_effect=stop_tun), \
             patch.object(db, "set_setting"):
            starting = asyncio.create_task(self.connection.start("tun"))
            await asyncio.wait_for(entered.wait(), 1)
            stopping = asyncio.create_task(self.connection.stop())
            await asyncio.sleep(0)
            self.assertEqual(events, ["start xray"])
            release.set()
            await asyncio.wait_for(asyncio.gather(starting, stopping), 1)
        self.assertEqual(events, ["start xray", "start tun", "stop tun", "stop xray"])

    async def test_stop_failure_does_not_leave_tun_without_xray(self):
        with patch.object(tun, "stop", return_value={"running": True}), patch.object(db, "set_setting") as save:
            with self.assertRaisesRegex(ConnectionError, "оставлен включённым"):
                await self.connection.stop()
        self.core.stop.assert_not_awaited()
        save.assert_not_called()

    async def test_select_while_stopped_does_not_start_xray(self):
        with patch.object(db, "list_node_tags", return_value=["node", "reserve"]), \
             patch.object(db, "set_setting") as save, patch.object(self.connection, "start_core") as start:
            result = await self.connection.select("reserve")
        self.assertEqual(result["selected"], "reserve")
        save.assert_called_once_with("selected_tag", "reserve")
        start.assert_not_awaited()

    def test_health_does_not_reuse_old_sample_after_restart(self):
        self.core.running = True
        sample = {"measured_at": self.collector.route_started_at - 1, "ok": 1, "delay_ms": 75}
        self.assertIsNone(self.connection.health(sample))
        sample["measured_at"] = time.time()
        self.assertEqual(self.connection.health(sample)["delay_ms"], 75)
        sample.update(ok=0, delay_ms=None)
        self.assertFalse(self.connection.health(sample)["ok"])


class CatalogTransactionTests(unittest.TestCase):
    def test_failed_node_replacement_preserves_previous_catalog(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, "DATA_DIR", Path(directory)), \
             patch.object(config, "DB_PATH", Path(directory) / "proxyhub-test.db"), \
             patch.object(db, "secure_path"):
            db.init()
            sub_id = db.upsert_sub("demo://sample", "test")
            node = {"tag": "first", "protocol": "demo", "server": "example.invalid", "port": 443, "outbound": {}}
            db.replace_nodes(sub_id, [node])
            with self.assertRaises(TypeError):
                db.replace_nodes(sub_id, [{**node, "tag": "broken", "outbound": object()}])
            self.assertEqual(db.list_node_tags(), ["first"])
            self.assertEqual(db.list_subs()[0]["node_count"], 1)

    def test_disabled_subscription_hidden_from_catalog_and_restored(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(config, "DATA_DIR", Path(directory)), \
             patch.object(config, "DB_PATH", Path(directory) / "proxyhub-test.db"), \
             patch.object(db, "secure_path"):
            db.init()
            first = db.upsert_sub("demo://first", "first")
            second = db.upsert_sub("demo://second", "second")
            node = {"tag": "node", "protocol": "demo", "server": "example.invalid", "port": 443, "outbound": {}}
            db.replace_nodes(first, [{**node, "tag": "a"}])
            db.replace_nodes(second, [{**node, "tag": "b"}])
            self.assertEqual(db.list_node_tags(), ["a", "b"])

            db.set_sub_enabled(second, False)
            self.assertFalse(db.list_subs()[1]["enabled"])
            self.assertEqual(db.list_node_tags(), ["a"])
            self.assertEqual([item["tag"] for item in db.list_nodes()], ["a"])
            self.assertEqual([item["tag"] for item in db.node_summaries()], ["a"])
            self.assertEqual(db.catalog_counts(), {"nodes": 1, "subs": 1})
            self.assertEqual(db.list_subs()[1]["node_count"], 1)

            db.set_sub_enabled(second, True)
            self.assertTrue(db.list_subs()[1]["enabled"])
            self.assertEqual(db.list_node_tags(), ["a", "b"])
            self.assertEqual(db.catalog_counts(), {"nodes": 2, "subs": 2})


if __name__ == "__main__":
    unittest.main()
