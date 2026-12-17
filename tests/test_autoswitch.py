import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import app.main as main
from app import config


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

        with patch.object(main, "collector") as collector, \
             patch.object(main, "core", FakeCore()), \
             patch.object(config, "DEMO", False), \
             patch.object(config, "AUTO_SWITCH_INTERVAL", 0.01), \
             patch.object(config, "AUTO_SWITCH_FAILS", 2), \
             patch.object(main, "_start_core_impl", side_effect=start) as switch, \
             patch.object(main.db, "list_node_tags", return_value=["bad", "good", "slower"]), \
             patch.object(main.db, "get_setting", return_value="1"), \
             patch.object(main.db, "add_event"):
            collector.selected = "bad"
            collector.can_probe = True
            collector.probe_node = AsyncMock(return_value=None)
            collector.probe_reserves = AsyncMock(side_effect=probes)
            task = asyncio.create_task(main._auto_switch_loop())
            try:
                await asyncio.wait_for(checked.wait(), 1)
                switch.assert_awaited_once_with("good")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
