"""Запуск, остановка и поиск процессов ядер без привязки к /proc (Linux и Windows)."""
import asyncio
import os
import signal
import subprocess
import sys

try:
    import psutil
except Exception:  # pragma: no cover - psutil есть в зависимостях
    psutil = None

IS_WINDOWS = os.name == "nt"


def _win_handle(pid: int, access: int):
    """Открыть процесс через WinAPI (без TERMINATE_PROCESS по сигналу 0)."""
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(access, False, int(pid))
    if not handle:
        return None
    return handle


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if IS_WINDOWS:
        # os.kill(pid, 0) на Windows завершает процесс — используем psutil/WinAPI
        if psutil is not None:
            try:
                return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
            except Exception:
                return False
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = _win_handle(pid, PROCESS_QUERY_LIMITED_INFORMATION)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _cmdline(pid: int) -> str:
    if psutil is not None:
        try:
            return " ".join(psutil.Process(pid).cmdline())
        except Exception:
            pass
    if IS_WINDOWS:
        return ""
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        return raw.replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def _exe(pid: int) -> str:
    if psutil is not None:
        try:
            return str(psutil.Process(pid).exe())
        except Exception:
            pass
    if IS_WINDOWS:
        return ""
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""


def process_start(pid: int) -> float:
    """Время запуска процесса (Unix-секунды) — защита от появления другого процесса с тем же PID."""
    if psutil is not None:
        try:
            return float(psutil.Process(pid).create_time())
        except Exception:
            return 0.0
    return 0.0


def start_identity(pid: int) -> dict:
    """Снимок процесса для служебных файлов: pid + время запуска."""
    return {"pid": int(pid), "started": process_start(pid)}


def identity_alive(identity: dict | None) -> bool:
    if not identity:
        return False
    pid = int(identity.get("pid") or 0)
    if pid <= 0 or not pid_alive(pid):
        return False
    started = float(identity.get("started") or 0.0)
    if started:
        now = process_start(pid)
        # допуск на округление в разных ОС
        return abs(now - started) < 1.0
    return True


def _cwd(pid: int) -> str:
    if psutil is not None:
        try:
            return str(psutil.Process(pid).cwd())
        except Exception:
            pass
    if IS_WINDOWS:
        return ""
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def is_our_core(pid: int | None, config_path, binary_name: str = "xray") -> bool:
    pid = pid or 0
    if pid <= 0 or not pid_alive(pid):
        return False
    cmd = _cmdline(pid)
    if not cmd:
        # на Windows без доступа к командной строке проверяем имя процесса
        if IS_WINDOWS and psutil is not None:
            try:
                return psutil.Process(pid).name().lower().startswith(binary_name.lower())
            except Exception:
                return False
        return False
    low = cmd.lower()
    if IS_WINDOWS:
        # пути сравнением через pathlib: нормализуем разделители и регистр
        from pathlib import PureWindowsPath
        cfg = PureWindowsPath(str(config_path)).name.lower()
        return binary_name.lower() in low and cfg in low
    return binary_name in low and str(config_path) in cmd


async def spawn_detached(
    argv: list[str],
    *,
    stdout=None,
    stderr=None,
    env: dict | None = None,
    cwd: str | None = None,
) -> asyncio.subprocess.Process:
    """Запустить процесс так, чтобы он пережил панель (отдельная сессия/группа)."""
    if IS_WINDOWS:
        if sys.platform == "win32" and sys.version_info >= (3, 7):
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            CREATE_NO_WINDOW = 0x08000000
            return await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=stdout if stdout is not None else asyncio.subprocess.DEVNULL,
                stderr=stderr if stderr is not None else asyncio.subprocess.DEVNULL,
                env=env,
                cwd=cwd,
                creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
            )
        return await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=stdout if stdout is not None else asyncio.subprocess.DEVNULL,
            stderr=stderr if stderr is not None else asyncio.subprocess.DEVNULL,
            env=env,
            cwd=cwd,
        )
    return await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=stdout if stdout is not None else asyncio.subprocess.DEVNULL,
        stderr=stderr if stderr is not None else asyncio.subprocess.DEVNULL,
        env=env,
        cwd=cwd,
        start_new_session=True,
    )


async def terminate_pid(pid: int, timeout: float = 5.0) -> None:
    """Аккуратно остановить процесс (SIGTERM на POSIX, terminate на Windows)."""
    if not pid_alive(pid):
        return
    if IS_WINDOWS and psutil is not None:
        try:
            p = psutil.Process(pid)
            p.terminate()
            try:
                p.wait(timeout=timeout)
                return
            except psutil.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
                return
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            import ctypes
            PROCESS_TERMINATE = 0x0001
            handle = _win_handle(pid, PROCESS_TERMINATE)
            if handle:
                try:
                    ctypes.windll.kernel32.TerminateProcess(handle, 1)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    loops = max(1, int(timeout / 0.1))
    for _ in range(loops):
        if not pid_alive(pid):
            return
        await asyncio.sleep(0.1)
    try:
        if IS_WINDOWS:
            if psutil is not None:
                psutil.Process(pid).kill()
            else:
                import ctypes
                handle = _win_handle(pid, 0x0001)
                if handle:
                    try:
                        ctypes.windll.kernel32.TerminateProcess(handle, 1)
                    finally:
                        ctypes.windll.kernel32.CloseHandle(handle)
        else:
            os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def terminate_pid_sync(pid: int, timeout: float = 5.0) -> None:
    try:
        asyncio.run(terminate_pid(pid, timeout))
    except RuntimeError:
        # уже внутри event loop — запускаем в отдельном потоке
        import threading
        t = threading.Thread(target=lambda: asyncio.run(terminate_pid(pid, timeout)))
        t.start()
        t.join()


def find_processes(name_fragment: str, config_fragment: str = "", cwd: str | None = None) -> list[int]:
    """Найти процессы по подстроке командной строки (для stop.sh / single-instance)."""
    found: list[int] = []
    me = os.getpid()
    parent = os.getppid()
    if psutil is None:
        return found
    for p in psutil.process_iter(["cmdline", "cwd", "name"]):
        try:
            if p.pid in (me, parent):
                continue
            # собственный shell-предок (например, bash -c "...") не подходит под остановку
            pname = os.path.basename((p.info.get("name") or "")).lower()
            if pname in ("bash", "sh", "dash", "zsh", "cmd.exe", "powershell.exe", "pwsh"):
                continue
            cmd = " ".join(p.info.get("cmdline") or [])
            if name_fragment not in cmd:
                continue
            if config_fragment and config_fragment not in cmd:
                continue
            if cwd is not None:
                try:
                    if os.path.realpath(p.info.get("cwd") or "") != os.path.realpath(cwd):
                        continue
                except Exception:
                    continue
            found.append(p.pid)
        except Exception:
            continue
    return found


def create_subprocess_detached(argv: list[str], **kwargs) -> subprocess.Popen:
    """Синхронный запуск фонового процесса (для CLI/лаунчера)."""
    if IS_WINDOWS:
        flags = 0x00000200 | 0x08000000 if sys.version_info >= (3, 7) else 0
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True, **kwargs)
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True, **kwargs)
