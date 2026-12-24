"""TUN-бэкенд для Linux: systemd-сервис proxyhub-tun + точечное правило sudoers."""
import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config

SUDOERS_PATH = "/etc/sudoers.d/proxyhub-tun"


def _systemctl() -> str:
    return shutil.which("systemctl") or "/usr/bin/systemctl"


def unit_path() -> str:
    return getattr(config, "TUN_UNIT_PATH", "/etc/systemd/system/proxyhub-tun.service")


def _pwd():
    """Модуль pwd есть только на POSIX; на Windows функции бэкенда не вызываются."""
    import pwd
    return pwd


def _user_home() -> str:
    try:
        return _pwd().getpwuid(os.getuid()).pw_dir
    except Exception:
        return str(Path.home())


def unit_matches() -> bool:
    """Установленный unit запускает актуальный sing-box/config и не привязан к старому каталогу."""
    try:
        text = open(unit_path(), encoding="utf-8").read()
    except OSError:
        return False
    # служба может запускаться от обычного пользователя из другого каталога (например, из ~/.local/share)
    # и с другим %h — требуем только актуальные бинарник и конфиг; при переносе data старый unit
    # перестаёт совпадать и панель предложит перенастроить TUN
    return f"ExecStart={config.SINGBOX_BIN}" in text and str(config.TUN_CONFIG) in text


def is_installed() -> bool:
    return unit_matches() and os.path.exists(config.SINGBOX_BIN) and bool(shutil.which("systemctl"))


async def _run(cmd: list[str], timeout: float = 10.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (
            proc.returncode if proc.returncode is not None else 1,
            out.decode("utf-8", "replace").strip(),
            err.decode("utf-8", "replace").strip(),
        )
    except FileNotFoundError:
        return 127, "", f"команда не найдена: {cmd[0]}"
    except asyncio.TimeoutError:
        return 124, "", "таймаут команды"


async def is_active() -> bool:
    rc, out, _ = await _run([_systemctl(), "is-active", config.TUN_SERVICE], timeout=5)
    return rc == 0 and out == "active"


def _explain_error(rc: int, err: str) -> str:
    low = err.lower()
    if "password is required" in low or "not allowed" in low or "terminal is required" in low or "a password is required" in low or "interactive authentication" in low:
        return "нет прав на управление TUN: настройте TUN кнопкой в настройках или командой `proxyhub setup-tun`"
    if "not found" in low or "not loaded" in low or "could not be found" in low:
        return "TUN-сервис не установлен: настройте TUN в настройках или командой `proxyhub setup-tun`"
    return err or f"systemctl завершился с кодом {rc}"


async def _command(action: str) -> tuple[int, str, str]:
    return await _run(
        ["sudo", "-n", _systemctl(), action, config.TUN_SERVICE],
        timeout=15,
    )


def run_user() -> str:
    if os.geteuid() == 0:
        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user:
            return sudo_user
        parent = os.getppid()
        try:
            return _pwd().getpwuid(os.stat(f"/proc/{parent}").st_uid).pw_name
        except Exception:
            pass
    return _pwd().getpwuid(os.geteuid()).pw_name


def build_unit(user: str, home: str) -> str:
    single = ["--disable-color", "run", "-c", str(config.TUN_CONFIG)]
    return f"""[Unit]
Description=ProxyHub TUN (sing-box -> Xray SOCKS)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={config.ROOT}
ExecStart={config.SINGBOX_BIN} {' '.join(single)}
Restart=on-failure
RestartSec=3
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
"""


def build_sudoers(user: str) -> str:
    systemctl = _systemctl()
    service = config.TUN_SERVICE
    return (
        f"{user} ALL=(root) NOPASSWD: {systemctl} start {service}, "
        f"{systemctl} stop {service}, {systemctl} restart {service}\n"
    )


def install(as_root: bool = False) -> tuple[bool, str]:
    """Установить unit и sudoers. Без root печатает инструкцию для sudo."""
    if os.geteuid() != 0:
        if as_root:
            return False, "требуются права root"
        script = shutil.which("proxyhub") or ""
        cmd = "setup-tun" if script else "-m app.cli setup-tun"
        return False, (
            "Для включения TUN нужны права администратора.\n"
            f"Выполните один раз: sudo {script or sys.executable} {cmd}"
        )
    user = run_user()
    try:
        home = _pwd().getpwnam(user).pw_dir
    except KeyError:
        return False, f"не найден пользователь {user}"
    if not os.path.exists(config.SINGBOX_BIN):
        return False, f"не найден {config.SINGBOX_BIN} — сначала скачайте ядра (`proxyhub install-cores`)"
    # начальный конфиг TUN (создаётся от имени пользователя, чтобы файл был его)
    try:
        subprocess.run(
            ["sudo", "-u", user, sys.executable, "-c", "from app.tun import write_config; write_config()"],
            cwd=str(config.ROOT), capture_output=True, timeout=30,
        )
    except Exception:
        pass
    unit = unit_path()
    os.makedirs(os.path.dirname(unit), exist_ok=True)
    with open(unit, "w", encoding="utf-8") as f:
        f.write(build_unit(user, home))
    os.chmod(unit, 0o644)
    with open(SUDOERS_PATH, "w", encoding="utf-8") as f:
        f.write(build_sudoers(user))
    os.chmod(SUDOERS_PATH, 0o440)
    if shutil.which("visudo"):
        r = subprocess.run(["visudo", "-cf", SUDOERS_PATH], capture_output=True, text=True)
        if r.returncode != 0:
            os.unlink(SUDOERS_PATH)
            return False, "ошибка проверки sudoers, файл удалён"
    subprocess.run([_systemctl(), "daemon-reload"], capture_output=True)
    return True, f"TUN настроен ({unit}, {SUDOERS_PATH})"


def uninstall() -> list[str]:
    removed = []
    if os.geteuid() != 0:
        return removed
    for path in (unit_path(), SUDOERS_PATH):
        try:
            if os.path.exists(path):
                os.unlink(path)
                removed.append(path)
        except OSError:
            pass
    if shutil.which("systemctl"):
        subprocess.run([_systemctl(), "daemon-reload"], capture_output=True)
    return removed
