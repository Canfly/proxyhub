import asyncio
import unittest
from unittest.mock import patch

import app.main as main
from app import config


class FakeCollector:
    selected = "bad"

    def probe_port(self, tag):
        return 22000

    async def _probe(self, port):
        return None


class FakeCore:
    running = True


class AutoSwitchTests(unittest.IsolatedAsyncioTestCase):
    async def test_switches_after_failures(self):
        calls = []

        async def fake_start(tag=None, mark_wanted=True):
            calls.append(tag)
            self.assertIsNotNone(calls)

        old_collector = main.collector
        old_core = main.core
        old_interval = config.AUTO_SWITCH_INTERVAL
        old_fails = config.AUTO_SWITCH_FAILS
        try:
            main.collector = FakeCollector()
            main.core = FakeCore()
            config.AUTO_SWITCH_INTERVAL = 0.02
            config.AUTO_SWITCH_FAILS = 2
            with patch.object(main, "_start_core_impl", side_effect=fake_start), \
                 patch.object(main.db, "list_node_tags", return_value=["bad", "good", "slower"]), \
                 patch.object(main.db, "latency_latest", return_value={
                     "bad": {"ok": 0, "delay_ms": None},
                     "good": {"ok": 1, "delay_ms": 120},
                     "slower": {"ok": 1, "delay_ms": 300},
                 }), \
                 patch.object(main.db, "get_setting", return_value="1"), \
                 patch.object(main.db, "set_setting"), \
                 patch.object(main.db, "add_event"):
                task = asyncio.create_task(main._auto_switch_loop())
                await asyncio.sleep(0.18)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        finally:
            main.collector = old_collector
            main.core = old_core
            config.AUTO_SWITCH_INTERVAL = old_interval
            config.AUTO_SWITCH_FAILS = old_fails
        self.assertIn("good", calls)
        self.assertNotIn("bad", calls)


if __name__ == "__main__":
    unittest.main()
