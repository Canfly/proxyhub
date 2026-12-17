import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from app import collector, config, core, main, pac, subscriptions, tun


class SubscriptionTests(unittest.TestCase):
    def test_xray_json_filters_warnings_and_dedupes_tags(self):
        cfg = {
            "remarks": "real profile",
            "outbounds": [
                {
                    "tag": "node",
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "1.1.1.1", "port": 443, "users": [{"id": "x"}]}]},
                },
                {
                    "tag": "node",
                    "protocol": "vless",
                    "settings": {"vnext": [{"address": "2.2.2.2", "port": 443, "users": [{"id": "x"}]}]},
                },
                {"tag": "direct", "protocol": "freedom"},
            ],
        }
        warn = {"remarks": "⚠️ Приложение не поддерживает HWID", "outbounds": cfg["outbounds"]}
        nodes = subscriptions.parse_subscription(json.dumps([warn, cfg]))
        self.assertEqual([n["tag"] for n in nodes], ["node", "node #2"])
        self.assertEqual(nodes[1]["server"], "2.2.2.2")

    def test_warning_only_raises(self):
        cfg = {"remarks": "⚠️ Приложение не поддерживает HWID", "outbounds": []}
        with self.assertRaises(ValueError):
            subscriptions.parse_subscription(json.dumps([cfg]))

    def test_vless_uri_xhttp(self):
        uri = (
            "vless://11111111-1111-1111-1111-111111111111@example.com:8443"
            "?type=xhttp&security=tls&sni=cdn.example.com&path=%2Ftest#MyNode"
        )
        node = subscriptions.parse_uri(uri)
        self.assertEqual(node["tag"], "MyNode")
        self.assertEqual(node["port"], 8443)
        self.assertEqual(node["outbound"]["streamSettings"]["network"], "xhttp")
        self.assertEqual(node["outbound"]["streamSettings"]["xhttpSettings"]["path"], "/test")

    def test_vless_reality_spider_x(self):
        uri = (
            "vless://11111111-1111-1111-1111-111111111111@31.76.3.212:24443"
            "?encryption=none&security=reality&type=tcp&flow=xtls-rprx-vision"
            "&sni=justfunk.xyz&fp=firefox&pbk=u5ZjiAzYZhICuKVDOdL2lpkS0shyj5kOFq_fKi2FgSs"
            "&sid=401a986bf141590d&spx=%2F#Finland"
        )
        node = subscriptions.parse_uri(uri)
        reality = node["outbound"]["streamSettings"]["realitySettings"]
        self.assertEqual(reality["spiderX"], "/")
        self.assertEqual(reality["fingerprint"], "firefox")
        self.assertEqual(node["outbound"]["settings"]["vnext"][0]["users"][0]["flow"], "xtls-rprx-vision")

    def test_base64_list(self):
        raw = "trojan://pass@example.com:443?sni=example.com#T1\n"
        b64 = base64.b64encode(raw.encode()).decode()
        nodes = subscriptions.parse_subscription(b64)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["protocol"], "trojan")

    def test_fetch_subscription_accepts_direct_uri(self):
        uri = (
            "vless://11111111-1111-1111-1111-111111111111@48.102.219.181:443"
            "?security=tls&sni=de132.tcpnet.fun&fp=firefox&type=ws"
            "&path=%2Fshop%2Fcheckout%2Fmerge#Germany"
        )
        nodes = subscriptions.fetch_subscription(uri)
        self.assertEqual(len(nodes), 1)
        node = nodes[0]
        self.assertEqual(node["tag"], "Germany")
        self.assertEqual(node["server"], "48.102.219.181")
        self.assertEqual(node["port"], 443)
        ss = node["outbound"]["streamSettings"]
        self.assertEqual(ss["network"], "ws")
        self.assertEqual(ss["wsSettings"]["path"], "/shop/checkout/merge")
        self.assertEqual(ss["tlsSettings"]["serverName"], "de132.tcpnet.fun")
        self.assertEqual(ss["tlsSettings"]["fingerprint"], "firefox")


class PacTests(unittest.TestCase):
    def test_all_mode_and_host_validation(self):
        text = pac.build_pac("all", "192.168.1.10")
        self.assertIn("PROXY 192.168.1.10:2081; SOCKS5 192.168.1.10:2080", text)
        self.assertIn("return 'DIRECT';", text)
        with self.assertRaises(ValueError):
            pac.build_pac("all", "bad'host")

    def test_telegram_mode(self):
        text = pac.build_pac("telegram", "192.168.1.10")
        self.assertIn("*.telegram.org", text)
        self.assertIn("*.t.me", text)


class CoreConfigTests(unittest.TestCase):
    def _node(self, tag):
        return {
            "tag": tag,
            "protocol": "vless",
            "server": "1.1.1.1",
            "port": 443,
            "outbound": {"tag": tag, "protocol": "vless", "settings": {}},
        }

    def test_selected_first_and_probe_rules(self):
        nodes = [self._node("a"), self._node("b")]
        cfg = core.build_config(nodes, "b")
        self.assertEqual(cfg["outbounds"][0]["tag"], "b")
        self.assertEqual(cfg["log"]["loglevel"], config.XRAY_LOGLEVEL)
        self.assertIn("b", [r.get("outboundTag") for r in cfg["routing"]["rules"]])
        self.assertEqual(len([i for i in cfg["inbounds"] if i["tag"].startswith("probe-")]), 2)

    def test_duplicate_tags_rejected(self):
        with self.assertRaises(ValueError):
            core.build_config([self._node("a"), self._node("a")], "a")


class TunConfigTests(unittest.TestCase):
    def test_config_routes_to_proxy_and_logs_to_file(self):
        cfg = tun.build_config()
        self.assertEqual(cfg["route"]["final"], "proxy")
        self.assertEqual(cfg["log"]["output"], str(config.TUN_LOG))
        self.assertNotIn("telegram", json.dumps(cfg).lower())

    def test_parse_log_lines_strips_ansi_and_level(self):
        raw = "\x1b[31mERROR\x1b[0m [123 5.0s] connection: failed\nWARN dns: slow\nplain line"
        items = tun.parse_log_lines(raw)
        self.assertEqual(items[0], ("error", "ERROR [123 5.0s] connection: failed"))
        self.assertEqual(items[1], ("warn", "WARN dns: slow"))
        self.assertEqual(items[2], ("info", "plain line"))

    def test_parse_log_lines_filters_noisy_direct_probe_errors(self):
        raw = (
            "ERROR [1 5.0s] connection: open connection to 81.94.148.80:443 "
            "using outbound/direct[direct]: dial tcp 81.94.148.80:443: i/o timeout\n"
            "ERROR dns: exchange failed for example.com. IN A: context deadline exceeded"
        )
        items = tun.parse_log_lines(raw)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][0], "error")
        self.assertIn("dns: exchange failed", items[0][1])


class CollectorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(config, "DEMO", False))
        self.collector = collector.Collector(SimpleNamespace(running=True, pid=123))
        self.collector.on_core_start(["active", "one", "two", "three", "four", "five"])

    async def test_concurrent_consumers_share_a_probe_and_one_sample(self):
        with patch.object(self.collector, "_probe", return_value=25) as probe, \
             patch.object(collector.db, "add_latency") as record:
            results = await asyncio.gather(self.collector.probe_node("one"), self.collector.probe_node("one"))
        self.assertEqual(results, [25, 25])
        probe.assert_awaited_once_with(config.PROBE_BASE + 1)
        record.assert_called_once_with("one", 25, True)

    async def test_catalog_batches_only_when_requested(self):
        now = time.time()
        with patch.object(self.collector, "probe_node", return_value=25) as probe, \
             patch.object(collector.db, "latency_latest", return_value={"active": {"ts": now}}) as latest:
            await self.collector._catalog_batch()
            probe.assert_not_awaited()
            latest.assert_not_called()
            self.collector.request_catalog(full=False)
            await self.collector._catalog_batch()
            self.assertEqual(probe.await_count, collector.CATALOG_BATCH)
            self.assertNotIn("active", [call.args[0] for call in probe.await_args_list])
            await self.collector._catalog_batch()
            self.assertEqual(probe.await_count, collector.CATALOG_BATCH)
            self.collector.request_catalog(full=True)
            await self.collector._catalog_batch()
            self.assertEqual(self.collector.catalog_pending, 2)
            await self.collector._catalog_batch()
            self.assertEqual(self.collector.catalog_pending, 0)

    async def test_reserve_requires_a_new_success_and_skips_recent_failures(self):
        now = time.time()
        with patch.object(collector.db, "latency_latest", return_value={
            "one": {"ts": now, "ok": True, "delay_ms": 1},
            "two": {"ts": now, "ok": False, "delay_ms": None},
            "three": {"ts": now - 700, "ok": True, "delay_ms": 2},
        }), patch.object(self.collector, "probe_node", side_effect={"one": None, "four": 100, "five": 50}.get) as probe:
            self.assertEqual(await self.collector.probe_reserves("active"), [(50, "five"), (100, "four")])
            self.assertEqual([call.args[0] for call in probe.await_args_list], ["one", "five", "four"])

    async def test_http_probe_requires_204_and_ignores_proxy_environment(self):
        real_client = httpx.AsyncClient
        for status in (204, 302, 503):
            with self.subTest(status=status):
                def respond(request):
                    self.assertEqual(str(request.url), "https://www.gstatic.com/generate_204")
                    return httpx.Response(status, headers={"location": "https://example.com/"})

                def client(**kwargs):
                    self.assertEqual(kwargs.pop("proxy"), "socks5h://127.0.0.1:22000")
                    self.assertFalse(kwargs["trust_env"])
                    return real_client(transport=httpx.MockTransport(respond), **kwargs)

                with patch.object(httpx, "AsyncClient", side_effect=client):
                    delay = await self.collector._probe(22000)
                if status == 204:
                    self.assertIsInstance(delay, int)
                else:
                    self.assertIsNone(delay)

    async def test_socks_probe_passes_hostname_to_proxy(self):
        received = asyncio.get_running_loop().create_future()

        async def socks_stub(reader, writer):
            try:
                await reader.readexactly(3)
                writer.write(b"\x05\x00")
                await writer.drain()
                header = await reader.readexactly(5)
                hostname = await reader.readexactly(header[4])
                port = await reader.readexactly(2)
                received.set_result((header[:4], hostname, int.from_bytes(port, "big")))
                writer.write(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_server(socks_stub, "127.0.0.1", 0) as server:
            self.assertIsNone(await self.collector._probe(server.sockets[0].getsockname()[1]))
            self.assertEqual(await asyncio.wait_for(received, 1), (b"\x05\x01\x00\x03", b"www.gstatic.com", 443))


class DemoApiTests(unittest.IsolatedAsyncioTestCase):
    def test_demo_environment_places_all_runtime_files_outside_working_data(self):
        code = """from app import config
assert not config.DATA_DIR.is_relative_to(config.ROOT / 'data')
for name in ('DB_PATH', 'CORE_CONFIG', 'CORE_LOG', 'CORE_PID', 'ACCESS_LOG', 'HWID_FILE', 'TUN_CONFIG', 'TUN_LOG'):
    assert getattr(config, name).parent == config.DATA_DIR, name
"""
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True,
            env={**os.environ, "PROXYHUB_DEMO": "1"}, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    async def test_protected_dashboard_and_tun_fallback_through_http(self):
        async with AsyncExitStack() as resources:
            temp = resources.enter_context(tempfile.TemporaryDirectory())
            directory = Path(temp)
            resources.enter_context(patch.multiple(
                config, DATA_DIR=directory, DEMO=True, PASSWORD="test-only",
                DB_PATH=directory / "demo.db", CORE_CONFIG=directory / "xray.json",
                CORE_LOG=directory / "xray.log", CORE_PID=directory / "xray.pid",
                ACCESS_LOG=directory / "access.log", HWID_FILE=directory / "hwid",
                TUN_CONFIG=directory / "tun.json", TUN_LOG=directory / "tun.log",
            ))
            resources.enter_context(patch.object(main.core, "_demo_running", False))
            resources.enter_context(patch.object(tun, "_demo_running", False))
            process = resources.enter_context(patch.object(asyncio, "create_subprocess_exec", side_effect=AssertionError("No real processes in demo")))
            subscription_fetch = resources.enter_context(patch.object(main, "fetch_subscription"))
            await resources.enter_async_context(main.app.router.lifespan_context(main.app))
            client = await resources.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://testserver",
            ))
            self.assertEqual((await client.get("/")).status_code, 200)
            self.assertEqual((await client.get("/wpad.dat")).status_code, 200)
            self.assertEqual((await client.get("/api/dashboard")).status_code, 401)
            client.headers["X-ProxyHub-Password"] = "test-only"

            initial = (await client.get("/api/dashboard")).json()
            self.assertFalse(initial["core_running"])
            self.assertIsNone(initial["health"])
            self.assertEqual(len((await client.get("/api/nodes")).json()["nodes"]), initial["nodes"])

            result = await client.post("/api/subs", json={"url": "https://example.invalid/subscription"})
            self.assertEqual(result.status_code, 400)
            subscription_fetch.assert_not_called()

            with patch.object(tun, "start", new_callable=AsyncMock, side_effect=RuntimeError("Не удалось запустить TUN")):
                result = await client.post("/api/connection/start", json={"mode": "tun"})
                self.assertEqual(result.status_code, 500)
                self.assertIn("Xray запущен", result.json()["detail"])
            partial = (await client.get("/api/dashboard")).json()
            self.assertTrue(partial["core_running"])
            self.assertFalse(partial["tun"]["running"])

            self.assertEqual((await client.post("/api/connection/mode", json={"mode": "tun"})).status_code, 200)
            self.assertTrue((await client.get("/api/dashboard")).json()["tun"]["running"])
            self.assertEqual((await client.post("/api/connection/stop")).status_code, 200)
            stopped = (await client.get("/api/dashboard")).json()
            self.assertFalse(stopped["core_running"])
            self.assertFalse(stopped["tun"]["running"])
            self.assertIsNone(stopped["health"])
            process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
