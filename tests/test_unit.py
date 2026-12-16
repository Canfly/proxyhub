import base64
import json
import unittest

from app import config, core, pac, subscriptions, tun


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

    def test_base64_list(self):
        raw = "trojan://pass@example.com:443?sni=example.com#T1\n"
        b64 = base64.b64encode(raw.encode()).decode()
        nodes = subscriptions.parse_subscription(b64)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["protocol"], "trojan")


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
    def test_modes(self):
        all_cfg = tun.build_config("all")
        self.assertEqual(all_cfg["route"]["final"], "proxy")
        tg_cfg = tun.build_config("telegram")
        self.assertEqual(tg_cfg["route"]["final"], "direct")
        with self.assertRaises(ValueError):
            tun.build_config("unknown")


if __name__ == "__main__":
    unittest.main()
