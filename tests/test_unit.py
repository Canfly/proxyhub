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


if __name__ == "__main__":
    unittest.main()
