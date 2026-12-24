"""Работа с ОС: открытие окна/браузера, повышение прав, установка автостарта и ярлыков."""
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")


def open_url(url: str) -> bool:
    try:
        return webbrowser.open(url, new=2)
    except Exception:
        return False


def find_browser_app() -> str | None:
    """Chromium/Chrome, поддерживающий режим --app (Linux)."""
    if IS_WINDOWS:
        candidates = [
            os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return c
        return None
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def browser_profile_dir(config_dir: Path) -> Path:
    path = config_dir / "browser-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


async def elevated(argv: list[str], timeout: float = 60.0) -> tuple[int, str, str]:
    """Выполнить команду с повышением прав (pkexec на Linux, UAC/runas на Windows)."""
    import asyncio
    if IS_WINDOWS:
        # PowerShell Start-Process -Verb RunAs; ждём завершения через -Wait, код возврата потерян,
        # поэтому проверяем результат отдельно.
        ps = (
            "Start-Process -FilePath $env:PROXYHUB_ELEV_EXE -ArgumentList $env:PROXYHUB_ELEV_ARGS "
            "-Verb RunAs -Wait -PassThru | ForEach-Object { exit $_.ExitCode }"
        )
        env = {**os.environ, "PROXYHUB_ELEV_EXE": argv[0], "PROXYHUB_ELEV_ARGS": subprocess.list2cmdline(argv[1:])}
        try:
            proc = await asyncio.create_subprocess_exec(
                "powershell", "-NoProfile", "-NonInteractive", "-Command", ps,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return proc.returncode or 0, out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip()
        except asyncio.TimeoutError:
            return 124, "", "таймаут запроса прав администратора"
        except OSError as exc:
            return 127, "", f"не удалось запросить права администратора: {exc}"
    if shutil.which("pkexec"):
        cmd = ["pkexec", *argv]
    elif shutil.which("sudo"):
        cmd = ["sudo", *argv]
    else:
        return 127, "", "не найдены pkexec/sudo"
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return proc.returncode or 0, out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip()
    except asyncio.TimeoutError:
        return 124, "", "таймаут запроса прав"
    except OSError as exc:
        return 127, "", f"не удалось запросить права: {exc}"


def is_admin() -> bool:
    if IS_WINDOWS:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def tray_available() -> bool:
    return False


def current_entrypoint() -> list[str]:
    """Команда для повторного запуска этого же приложения (frozen exe или python -m app.cli)."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "app.cli"]


# --- ярлыки и автозапуск ----------------------------------------------------

def install_desktop_linux(command, *, source_root: Path | None = None, workdir: Path | None = None, icon_dir: Path | None = None) -> list[Path]:
    """Ярлык в меню приложений и на рабочем столе (без root).

    command — готовый argv запуска (собранный exe или python -m app.cli ...).
    """
    apps = Path.home() / ".local/share/applications"
    apps.mkdir(parents=True, exist_ok=True)
    root = Path(source_root or Path.cwd())
    icon = Path(icon_dir or root) / "static/icon.svg"
    path_dir = Path(workdir) if workdir else Path(command[0]).resolve().parent
    # python из .venv симлинкован на системный — реальный путь нужен только для Path,
    # а запуск идёт через путь из .venv (он в command[0])
    exec_line = " ".join(_quote(str(a)) for a in command)
    desktop = f"""[Desktop Entry]
Type=Application
Version=1.0
Name=ProxyHub
Comment=Локальный прокси-клиент и панель управления
Exec={exec_line}
Path={path_dir}
Icon={icon}
Terminal=false
Categories=Network;
StartupWMClass=ProxyHub
"""
    target = apps / "proxyhub.desktop"
    target.write_text(desktop, encoding="utf-8")
    os.chmod(target, 0o644)
    written = [target]
    desktop_dir = Path.home() / "Desktop"
    if desktop_dir.is_dir():
        link = desktop_dir / "proxyhub.desktop"
        link.write_text(desktop, encoding="utf-8")
        os.chmod(link, 0o755)
        if shutil.which("gio"):
            subprocess.run(["gio", "set", str(link), "metadata::trusted", "true"], capture_output=True)
        written.append(link)
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(apps)], capture_output=True)
    return written


_SPECIAL = set(' "\\\'<>~|&;$*?#()`')


def _quote(value: str) -> str:
    if not value or any(c in _SPECIAL for c in value):
        return '"' + value.replace('"', '\\"') + '"'
    return value


def uninstall_desktop_linux() -> list[Path]:
    removed = []
    for p in (Path.home() / ".local/share/applications/proxyhub.desktop", Path.home() / "Desktop/proxyhub.desktop"):
        if p.exists():
            p.unlink()
            removed.append(p)
    return removed


def install_start_menu_windows(name: str, target: str, args: str, icon: str) -> Path:
    """Ярлык в меню Пуск текущего пользователя через PowerShell (без COM из Python)."""
    start_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"
    start_menu.mkdir(parents=True, exist_ok=True)
    link = start_menu / f"{name}.lnk"
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        "$s.TargetPath=$env:TGT;$s.Arguments=$env:ARG;$s.IconLocation=$env:ICO;"
        "$s.Description='ProxyHub';$s.Save()"
    )
    env = {**os.environ, "LNK": str(link), "TGT": target, "ARG": args, "ICO": icon}
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True)
    return link


def uninstall_start_menu_windows(name: str) -> list[Path]:
    removed = []
    for base in (os.environ.get("APPDATA", ""), os.environ.get("PROGRAMDATA", "")):
        if not base:
            continue
        p = Path(base) / "Microsoft/Windows/Start Menu/Programs" / f"{name}.lnk"
        if p.exists():
            try:
                p.unlink()
                removed.append(p)
            except OSError:
                pass
    return removed
