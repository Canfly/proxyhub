"""TUN-бэкенд для Windows: sing-box (Wintun) как служба Windows через sc.exe.

Однократная настройка выполняется с правами администратора (запрос UAC):
  * служба ProxyHubTUN запускает sing-box от имени LocalSystem с конфигом data/tun.json;
  * доступ к управлению службой даётся текущему пользователю через `sc sdset`
    (SERVICE_START/SERVICE_STOP/SERVICE_QUERY_STATUS/SERVICE_PAUSE_CONTINUE/READ_CONTROL).
После этого панель (без прав администратора) запускает и останавливает службу
обычным `sc start/stop/query` — без запроса UAC на каждое переключение.
"""
import asyncio
import os
import re
import shutil
import subprocess

from . import config

# PUBLIC — управление статусом/запуском/остановкой/паузой/продолжением (0.8, 0.128, 0.256, 0.512, 0.2048 = 0xF88)
_RIGHTS = 0xF88


def _sc() -> str:
    return shutil.which("sc") or "sc.exe"


def task_name() -> str:
    return getattr(config, "TUN_WIN_TASK", "ProxyHubTUN")


def service_binary() -> str:
    return f'"{config.SINGBOX_BIN}" --disable-color run -c "{config.TUN_CONFIG}"'


def _sid_of_user() -> str | None:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "([System.Security.Principal.WindowsIdentity]::GetCurrent()).User.Value"],
            capture_output=True, text=True, timeout=15,
        )
        value = (r.stdout or "").strip()
        if re.fullmatch(r"S-1-[0-9-]+", value):
            return value
    except Exception:
        pass
    return None


def build_sddl(user_sid: str | None) -> str:
    """SDDL для службы: SYSTEM и Administrators — полный доступ, пользователь — управление."""
    acl = "O:SYG:SYD:(A;;FA;;;SY)(A;;FA;;;BA)"
    if user_sid:
        acl += f"(A;;0x{_RIGHTS:X};;;{user_sid})"
    return acl


async def _run(cmd: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (proc.returncode if proc.returncode is not None else 1,
                out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip())
    except FileNotFoundError:
        return 127, "", f"команда не найдена: {cmd[0]}"
    except asyncio.TimeoutError:
        return 124, "", "таймаут команды"


def _sc_state(out: str) -> str:
    m = re.search(r"STATE\s*:\s*\d+\s+(\w+)", out or "")
    if m:
        return m.group(1).upper()
    low = (out or "").lower()
    for word in ("running", "stopped", "start_pending", "stop_pending"):
        if word in low:
            return word.upper()
    return ""


def is_installed() -> bool:
    if not (config.SINGBOX_BIN and shutil.which("sc")):
        return False
    try:
        r = subprocess.run([_sc(), "query", task_name()], capture_output=True, text=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


async def is_active() -> bool:
    rc, out, err = await _run([_sc(), "query", task_name()], timeout=10)
    text = out if out else err
    return _sc_state(text) in ("RUNNING", "4")


def _explain_error(rc: int, out: str, err: str) -> str:
    text = f"{out} {err}".lower()
    if "access is denied" in text or "отказано в доступе" in text or rc == 5:
        return "нет прав на управление TUN: настройте TUN кнопкой в настройках (нужны права администратора)"
    if "1060" in text or "does not exist" in text or "не существует" in text:
        return "TUN-служба не установлена: настройте TUN в настройках"
    return (err or out or f"sc завершился с кодом {rc}")


async def _command(action: str) -> tuple[int, str, str]:
    return await _run([_sc(), action, task_name()], timeout=20)


async def status(force: bool = False) -> dict:
    installed = is_installed()
    running = await is_active() if installed else False
    return {
        "installed": installed,
        "available": bool(config.SINGBOX_BIN and shutil.which("sc")),
        "running": running,
    }


async def start(force: bool = False) -> None:
    if not is_installed():
        raise RuntimeError("TUN не настроен: настройте TUN в настройках (нужны права администратора)")
    # перезапуск, чтобы подхватить свежий конфиг
    await _command("stop")
    for _ in range(30):
        if not await is_active():
            break
        await asyncio.sleep(0.2)
    rc, out, err = await _command("start")
    if rc != 0 and not await is_active():
        raise RuntimeError(_explain_error(rc, out, err))


async def stop() -> None:
    if not is_installed():
        return
    if not await is_active():
        return
    rc, out, err = await _command("stop")
    if rc != 0 and await is_active():
        raise RuntimeError(_explain_error(rc, out, err))


# --- установка (от имени администратора) ------------------------------------

def install_admin() -> tuple[bool, str]:
    """Создать/обновить службу TUN. Требует прав администратора."""
    if os.name != "nt":
        return False, "Windows-модуль доступен только на Windows"
    from .platform.shell import is_admin
    if not is_admin():
        return False, "требуются права администратора"
    if not os.path.exists(config.SINGBOX_BIN):
        return False, f"не найден {config.SINGBOX_BIN} — сначала скачайте ядра"
    # начальный конфиг от имени панели уже создан app.tun.write_config()
    from .tun import write_config
    write_config()
    sc = _sc()
    subprocess.run([sc, "stop", task_name()], capture_output=True, timeout=15)
    subprocess.run([sc, "delete", task_name()], capture_output=True, timeout=15)
    r = subprocess.run(
        [sc, "create", task_name(), "binPath=", service_binary(), "start=", "demand",
         "DisplayName=", "ProxyHub TUN", "type=", "own"],
        capture_output=True, text=True, timeout=15,
    )
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "sc create завершился с ошибкой").strip()
    # падение sing-box перезапускаем службой
    subprocess.run([sc, "failure", task_name(), "reset=", "86400", "actions=", "restart/3000/restart/3000/restart/5000"],
                   capture_output=True, timeout=15)
    subprocess.run([sc, "failureflag", task_name(), "1"], capture_output=True, timeout=15)
    # даём текущему пользователю управлять службой без повышения прав
    sid = _sid_of_user()
    if sid:
        subprocess.run([sc, "sdset", task_name(), build_sddl(sid)], capture_output=True, timeout=15)
    return True, f"TUN настроен (служба {task_name()})"


def uninstall_admin() -> list[str]:
    removed = []
    if os.name != "nt":
        return removed
    from .platform.shell import is_admin
    if not is_admin():
        return removed
    sc = _sc()
    subprocess.run([sc, "stop", task_name()], capture_output=True, timeout=15)
    r = subprocess.run([sc, "delete", task_name()], capture_output=True, timeout=15)
    if r.returncode == 0:
        removed.append(f"служба {task_name()}")
    return removed

