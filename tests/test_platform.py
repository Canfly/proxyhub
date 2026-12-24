import asyncio
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import bootstrap, config, installation
from app.platform import proc, shell


class ManifestTests(unittest.TestCase):
    def test_manifest_has_required_platforms_and_hashes(self):
        manifest = bootstrap.load_manifest()
        for name in ("xray", "singbox"):
            pkg = manifest["packages"][name]
            for key in ("linux-amd64", "linux-arm64", "windows-amd64"):
                self.assertIn(key, pkg["platforms"], f"{name} {key}")
                plat = pkg["platforms"][key]
                self.assertRegex(plat["sha256"], r"^[0-9a-f]{64}$")
                self.assertTrue(plat["url"].startswith("https://github.com/"))
                self.assertTrue(plat["member"].startswith(plat["binary"].split(".")[0]) or plat["binary"] in plat["member"])

    def test_windows_xray_ships_wintun(self):
        manifest = bootstrap.load_manifest()
        extra = [e["name"] for e in manifest["packages"]["xray"]["platforms"]["windows-amd64"]["extra"]]
        self.assertIn("wintun.dll", extra)
        self.assertIn("geoip.dat", extra)


class BootstrapInstallTests(unittest.TestCase):
    def _manifest(self, tmp: Path, archive: Path) -> Path:
        import hashlib
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        manifest = {
            "packages": {
                "demo": {
                    "version": "1",
                    "platforms": {
                        bootstrap.platform_key(): {
                            "url": f"https://example.invalid/{archive.name}",
                            "archive_name": archive.name,
                            "sha256": digest,
                            "binary": "demo-core",
                            "member": "pkg/demo-core",
                            "extra": [{"name": "geoip.dat", "member": "pkg/geoip.dat"}],
                        }
                    },
                }
            }
        }
        path = tmp / "versions.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def _install(self, manifest, out, force):
        def fake_download(client, url, dest, sha256, progress=None):
            import shutil
            shutil.copyfile(manifest.parent / url.rsplit("/", 1)[-1], dest)
            import hashlib
            if hashlib.sha256(dest.read_bytes()).hexdigest() != sha256:
                raise RuntimeError("не сходится SHA-256")
        with patch.object(bootstrap, "_download", side_effect=fake_download):
            return bootstrap.install_cores(out, manifest=manifest, packages=["demo"], force=force)

    def test_install_cores_verifies_hash_extracts_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            archive = tmp / "demo.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("pkg/demo-core", b"#!/bin/sh\nexit 0\n" + b"0" * 2048)
                zf.writestr("pkg/geoip.dat", b"x" * 2048)
            manifest = self._manifest(tmp, archive)
            out = tmp / "cores"
            report = self._install(manifest, out, force=True)
            self.assertEqual(report["platform"], bootstrap.platform_key())
            self.assertTrue((out / "demo-core").exists())
            self.assertTrue((out / "geoip.dat").exists())
            if os.name != "nt":
                self.assertTrue(os.access(out / "demo-core", os.X_OK))
            again = self._install(manifest, out, force=False)
            self.assertTrue(again["installed"][0]["skipped"])

    def test_install_cores_rejects_bad_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            archive = tmp / "demo.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("pkg/demo-core", b"0" * 2048)
            manifest = self._manifest(tmp, archive)
            data = json.loads(manifest.read_text())
            data["packages"]["demo"]["platforms"][bootstrap.platform_key()]["sha256"] = "0" * 64
            manifest.write_text(json.dumps(data))
            out = tmp / "cores"
            with self.assertRaises(RuntimeError):
                self._install(manifest, out, force=True)
            self.assertFalse((out / "demo-core").exists())

    def test_install_from_dir_copies_known_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            src.mkdir()
            (src / "xray").write_bytes(b"x" * 2048)
            (src / "sing-box").write_bytes(b"s" * 2048)
            (src / "geoip.dat").write_bytes(b"g")
            copied = bootstrap.install_from_dir(src, dst)
            self.assertEqual(copied, ["geoip.dat", "sing-box", "xray"])
            self.assertTrue((dst / "xray").exists())


class TUNBackendTests(unittest.TestCase):
    def test_backend_matches_platform(self):
        from app import tun, tun_linux, tun_windows
        self.assertIs(tun._backend(), tun_windows if os.name == "nt" else tun_linux)

    def test_linux_unit_and_sudoers_do_not_hardcode_snap_or_project_paths(self):
        from app import tun_linux
        unit = tun_linux.build_unit("alice", "/home/alice")
        self.assertIn(str(config.SINGBOX_BIN), unit)
        self.assertIn(str(config.TUN_CONFIG), unit)
        self.assertNotIn("User=", unit)
        sudoers = tun_linux.build_sudoers("alice")
        self.assertIn("NOPASSWD", sudoers)
        self.assertNotIn("*", sudoers)

    def test_windows_sddl_grants_control_to_current_user(self):
        from app import tun_windows
        sddl = tun_windows.build_sddl("S-1-5-21-1-2-3-1001")
        self.assertIn("(A;;FA;;;BA)", sddl)
        self.assertIn("0xF88;;;S-1-5-21-1-2-3-1001", sddl)
        self.assertNotIn("0xF88;;;", tun_windows.build_sddl(None))
        self.assertIn("sing-box", tun_windows.service_binary())


class ProcessTests(unittest.TestCase):
    def test_is_our_core_uses_psutil_and_command_line(self):
        me = os.getpid()
        cmd = " ".join(proc._cmdline(me))
        self.assertTrue(proc._cmdline(me))
        # текущий процесс не является xray
        self.assertFalse(proc.is_our_core(me, "/tmp/xray.json"))
        self.assertFalse(proc.is_our_core(99999999, "/tmp/xray.json"))

    def test_spawn_detached_and_terminate(self):
        async def scenario():
            p = await proc.spawn_detached(
                [sys.executable, "-c", "import time; time.sleep(30)"] if os.name != "nt" else
                [sys.executable, "-c", "import time; time.sleep(30)"],
            )
            self.assertTrue(proc.pid_alive(p.pid))
            await proc.terminate_pid(p.pid, timeout=3)
            await asyncio.sleep(0.2)
            self.assertFalse(proc.pid_alive(p.pid))
        asyncio.run(scenario())


class NetworkTests(unittest.TestCase):
    def test_port_free_and_lan_ip(self):
        from app.platform import net
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        self.assertFalse(net.port_free("127.0.0.1", port))
        s.close()
        self.assertTrue(net.port_free("127.0.0.1", port))
        # lan_ipv4 возвращает либо IPv4, либо None, но не падает на обеих ОС
        ip = net.lan_ipv4()
        self.assertTrue(ip is None or ip.count(".") == 3)


class ShellTests(unittest.TestCase):
    def test_browser_profile_dir_and_open_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = shell.browser_profile_dir(Path(tmp))
            self.assertTrue(path.is_dir())
        with patch("app.platform.shell.webbrowser.open", return_value=True):
            self.assertTrue(shell.open_url("http://127.0.0.1:1/"))


class IntegrityTests(unittest.TestCase):
    def test_integrity_reports_platform_and_paths(self):
        with patch.object(config, "BIN_DIR", Path("/nonexistent")), \
             patch.object(config, "CORES_DIR", Path("/nonexistent")), \
             patch.object(config, "CORE_BIN", "/nonexistent/xray"), \
             patch.object(config, "SINGBOX_BIN", "/nonexistent/sing-box"):
            data = installation.integrity()
        self.assertIn("platform", data)
        self.assertFalse(data["cores_ready"])
        self.assertIn("data_dir", data)


class ApiSetupTests(unittest.TestCase):
    def test_install_status_is_public_and_reflects_cores(self):
        from fastapi.testclient import TestClient

        with patch.object(installation, "integrity", return_value={
            "version": "test", "cores_ready": False, "tun_installed": False, "demo": True,
        }):
            from app import main
            with patch.object(config, "PASSWORD", "secret"):
                client = TestClient(main.app)
                r = client.get("/api/install/status")
                self.assertEqual(r.status_code, 200)
                self.assertFalse(r.json()["cores_ready"])
                self.assertIn("busy", r.json())

    def test_lan_access_requires_password_and_writes_config(self):
        from fastapi.testclient import TestClient
        from app import db, main
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cfg = tmp / "config"
            data = tmp / "data"
            data.mkdir(parents=True, exist_ok=True)
            with patch.multiple(
                config,
                CONFIG_DIR=cfg, DATA_DIR=data, DB_PATH=data / "test.db",
                CORE_CONFIG=data / "xray.json", CORE_LOG=data / "xray.log", CORE_PID=data / "xray.pid",
                ACCESS_LOG=data / "access.log", HWID_FILE=data / "hwid",
                TUN_CONFIG=data / "tun.json", TUN_LOG=data / "tun.log",
                PASSWORD="", LISTEN_HOST="127.0.0.1",
            ):
                db.init()
                try:
                    client = TestClient(main.app)
                    r = client.post("/api/settings/lan", json={"enabled": True})
                    self.assertEqual(r.status_code, 400)
                    r = client.post("/api/settings/lan", json={"enabled": True, "password": "abc"})
                    self.assertEqual(r.status_code, 400)
                    r = client.post("/api/settings/lan", json={"enabled": True, "password": "strong-pass"})
                    self.assertEqual(r.status_code, 200, r.text)
                    saved = json.loads((cfg / "config.json").read_text(encoding="utf-8"))
                    self.assertEqual(saved["proxyhub_web_host"], "0.0.0.0")
                    self.assertEqual(saved["proxyhub_password"], "strong-pass")
                    self.assertEqual(config.PASSWORD, "strong-pass")
                    r = client.post("/api/settings/lan", json={"enabled": False}, headers={"x-proxyhub-password": "strong-pass"})
                    self.assertEqual(r.status_code, 200)
                    self.assertEqual(json.loads((cfg / "config.json").read_text(encoding="utf-8"))["proxyhub_web_host"], "127.0.0.1")
                finally:
                    config.PASSWORD = ""

if __name__ == "__main__":
    unittest.main()
