"""Операции установки: ядра, ярлыки, TUN, диагностика, удаление (CLI и API)."""
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from . import bootstrap, config
from .platform import net, proc, shell

with (config.ROOT / "pyproject.toml").open("rb") as metadata:
    PACKAGE_VERSION = tomllib.load(metadata)["project"]["version"]


def _python_cmd() -> list[str]:
    if config.FROZEN:
        return [sys.executable]
    return [sys.executable, "-m", "app.cli"]


def integrity() -> dict:
    """Краткий отчёт для UI: готовы ли ядра, что ещё можно автоустановить."""
    cores = bootstrap.core_files_present()
    report = {
        "version": PACKAGE_VERSION,
        "platform": bootstrap.platform_key(),
        "frozen": config.FROZEN,
        "demo": config.DEMO,
        "cores": cores,
        "cores_ready": cores["core"] and cores["singbox"] and cores["assets"] and (os.name != "nt" or (Path(config.CORE_BIN).parent / "wintun.dll").exists()),
        "cores_dir": str(config.CORES_DIR),
        "core_path": config.CORE_BIN,
        "singbox_path": config.SINGBOX_BIN,
        "assets_dir": config.ASSET_DIR,
        "data_dir": str(config.DATA_DIR),
        "config_dir": str(config.CONFIG_DIR),
        "tun_installed": False,
        "tun_setup_supported": True,
        "desktop_supported": os.name == "nt" or sys.platform.startswith("linux"),
        "shortcut_installed": shortcuts_installed(),
        "browser": shell.find_browser_app() or "",
    }
    try:
        from . import tun
        report["tun_installed"] = tun.is_installed()
    except Exception:
        pass
    return report


def setup_tun() -> dict:
    """Выполнить установку TUN: сразу, если есть права, иначе через запрос повышения прав."""
    from . import tun
    if not bootstrap.cores_ready():
        return {"ok": False, "error": "Сначала скачайте ядра (Xray и sing-box)"}
    if shell.is_admin():
        ok, msg = tun.install(as_root=True)
    else:
        if os.name == "nt":
            argv = [*_python_cmd(), "setup-tun", "--elevated"]
        else:
            # на Linux команда должна выполниться от root; python/launcher должны быть доступны
            argv = [*_python_cmd(), "setup-tun", "--elevated"]
        import asyncio

        async def _run():
            return await shell.elevated(argv, timeout=90)

        try:
            rc, out, err = asyncio.run(_run())
        except RuntimeError:
            # уже внутри события — отдаём в отдельном потоке
            import threading
            box: dict = {}

            def worker():
                import asyncio as _a
                try:
                    box["v"] = _a.run(_run())
                except Exception as exc:
                    box["v"] = (1, "", str(exc))

            t = threading.Thread(target=worker)
            t.start()
            t.join()
            rc, out, err = box.get("v", (1, "", "не удалось запросить права"))
        ok = rc == 0
        msg = (out or err or ("готово" if ok else f"код {rc}")).strip()
    if ok:
        from . import db
        db.add_event("info", f"TUN настроен: {msg}")
    return {"ok": ok, "message": msg}


def setup_tun_elevated() -> int:
    """Точка входа для запущенного с повышением прав процесса (install TUN)."""
    from . import tun
    ok, msg = tun.install(as_root=True)
    print(msg)
    return 0 if ok else 1


def _desktop_command() -> list[str]:
    """Команда запуска приложения из ярлыка."""
    if config.FROZEN:
        return [str(Path(sys.executable).resolve()), "run", "--stop-on-close", "--no-console"]
    return [*_python_cmd(), "run", "--stop-on-close"]


def _desktop_entry_text() -> str:
    try:
        return (Path.home() / ".local/share/applications/proxyhub.desktop").read_text(encoding="utf-8")
    except OSError:
        return ""


def shortcuts_installed() -> bool:
    if os.name == "nt":
        link = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/ProxyHub.lnk"
        if not link.exists():
            return False
        try:
            raw = link.read_bytes()
            text = raw.decode("utf-16-le", "ignore") + raw.decode("utf-8", "ignore")
        except OSError:
            return False
        if config.FROZEN:
            return str(Path(sys.executable).resolve()) in text
        return str(config.ROOT) in text and "-m app.cli" in text
    text = _desktop_entry_text()
    if not text:
        return False
    cmd = _desktop_command()
    if config.FROZEN:
        return f"Exec={cmd[0]}" in text
    return f"Path={config.ROOT}" in text and "app.cli" in text and "run" in text


def setup_shortcuts() -> dict:
    """Установить ярлык в меню/на рабочем столе/в меню Пуск."""
    written: list[str] = []
    try:
        if os.name == "nt":
            cmd = _desktop_command()
            target = cmd[0]
            args = subprocess.list2cmdline(cmd[1:])
            icon = target if not config.FROZEN else str(Path(target).parent / "static" / "icon.svg")
            link = shell.install_start_menu_windows("ProxyHub", target, args, icon)
            written.append(str(link))
        elif sys.platform.startswith("linux"):
            cmd = _desktop_command()
            written = [str(p) for p in shell.install_desktop_linux(
                cmd,
                source_root=Path(cmd[0]).parent,
                workdir=Path(cmd[0]).parent,
                icon_dir=config.ROOT,
            )]
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": bool(written), "paths": written}


def uninstall(remove_data: bool = False, elevated: bool = False) -> dict:
    """Удалить системные интеграции: TUN, ярлыки, автозапуск, при желании данные."""
    from . import tun
    removed: list[str] = []
    if os.name == "nt":
        removed.extend(shell.uninstall_start_menu_windows("ProxyHub"))
        if elevated or shell.is_admin():
            removed.extend(tun.uninstall())
    else:
        removed.extend(shell.uninstall_desktop_linux())
        if elevated or shell.is_admin():
            removed.extend(Path(p) for p in tun.uninstall())
            autostart = Path.home() / ".config/systemd/user/proxyhub.service"
            if autostart.exists():
                if shutil.which("systemctl"):
                    subprocess.run(["systemctl", "--user", "disable", "--now", "proxyhub.service"], capture_output=True)
                autostart.unlink(missing_ok=True)
                removed.append(autostart)
    if remove_data:
        for folder in {config.DATA_DIR, config.CONFIG_DIR}:
            if folder.exists() and not str(folder).startswith("/"):
                shutil.rmtree(folder, ignore_errors=True)
                removed.append(folder)
    return {"ok": True, "removed": [str(p) for p in removed]}


def doctor() -> list[dict]:
    """Диагностика для CLI и панели."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("python", sys.version_info >= (3, 11), sys.version.split()[0])
    for item in bootstrap.verify_cores():
        add(f"ядро {item['name']}", item["exists"] and item["runs"], item["version"] or item["path"])
    for name, port in (
        ("панель", config.WEB_PORT),
        ("SOCKS", config.SOCKS_PORT),
        ("HTTP", config.HTTP_PORT),
        ("Xray API", config.API_PORT),
    ):
        free = net.port_free("127.0.0.1", port)
        add(f"порт {name} ({port})", free, "свободен" if free else "занят — измените PROXYHUB_*_PORT или освободите порт")
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        test = config.DATA_DIR / ".write-test"
        test.write_text("ok")
        test.unlink()
        add("каталог данных", True, str(config.DATA_DIR))
    except Exception as exc:
        add("каталог данных", False, f"{config.DATA_DIR}: {exc}")
    from . import tun
    installed = tun.is_installed()
    add("TUN настроен", installed or config.DEMO, "да" if installed else tun.setup_hint())
    if os.name == "nt":
        add("ярлык меню Пуск", (Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/ProxyHub.lnk").exists())
    else:
        add("ярлык меню приложений", (Path.home() / ".local/share/applications/proxyhub.desktop").exists())
        add("mDNS/avahi (опционально)", True, "используется встроенный zeroconf")
    add("LAN-IP", bool(net.lan_ipv4()), net.lan_ipv4() or "не определён")
    return checks
