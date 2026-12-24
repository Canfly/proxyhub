"""Единая точка входа ProxyHub: установка, запуск, остановка, TUN, диагностика."""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import bootstrap, config, installation

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")


# --- single instance --------------------------------------------------------

class InstanceLock:
    """Межпроцессная блокировка (POSIX flock / Windows msvcrt.locking)."""

    def __init__(self, path: Path):
        self.path = path
        self.fh = None

    def acquire(self) -> bool:
        config.ensure_config_dir()
        self.fh = open(self.path, "a+b")
        try:
            if IS_WINDOWS:
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fh.seek(0)
            self.fh.truncate()
            self.fh.write(str(os.getpid()).encode())
            self.fh.flush()
            return True
        except OSError:
            try:
                self.fh.close()
            except Exception:
                pass
            self.fh = None
            return False

    def release(self) -> None:
        if not self.fh:
            return
        try:
            if IS_WINDOWS:
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            self.fh.close()
        except Exception:
            pass
        self.fh = None


def _url(host: str | None = None) -> str:
    host = host or ("127.0.0.1" if config.LISTEN_HOST in ("0.0.0.0", "") else config.LISTEN_HOST)
    return f"http://{host}:{config.WEB_PORT}/"


def _http_ok(url: str, timeout: float = 1.5) -> bool:
    from urllib.request import Request, urlopen
    try:
        with urlopen(Request(url), timeout=timeout) as resp:
            return resp.status < 500
    except Exception:
        return False


def _server_ready(port: int | None = None, timeout: float = 1.0) -> bool:
    port = port or config.WEB_PORT
    return _http_ok(f"http://127.0.0.1:{port}/api/state", timeout=timeout)


def _wait_server(port: int, timeout: float = 25.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _server_ready(port, 1.0):
            return True
        time.sleep(0.25)
    return False


# --- сервер -----------------------------------------------------------------

def _uvicorn_app():
    """Объект приложения для uvicorn.

    В исходниках передаём строку — так тесты и перезагрузка подхватывают актуальный app;
    в собранном exe (замороженный импорт) — сам объект.
    """
    if config.FROZEN:
        from .main import app
        return app
    return "app.main:app"


def _write_shutdown_token() -> None:
    """Токен для POST /api/shutdown (лежит только в каталоге конфигурации, 0600)."""
    import secrets
    config.ensure_config_dir()
    path = config.CONFIG_DIR / "shutdown.token"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if not token:
        token = secrets.token_hex(24)
        path.write_text(token, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _make_server(host: str, port: int):
    import uvicorn
    config.ensure_config_dir()
    _write_shutdown_token()
    server = uvicorn.Server(uvicorn.Config(_uvicorn_app(), host=host, port=port, access_log=False, log_level="warning"))
    # чтобы /api/shutdown мог выставить should_exit у объекта сервера
    try:
        from . import main as _main
        _main.app.state.server = server
    except Exception:
        pass
    return server


def _run_server(host: str, port: int) -> int:
    server = _make_server(host, port)
    server.run()
    return 0


def _spawn_server(host: str, port: int) -> bool:
    """Запустить сервер в фоне (отдельная сессия) и дождаться готовности."""
    from .platform import proc
    config.ensure_config_dir()
    log = open(config.SERVER_LOG, "ab")
    if config.FROZEN:
        argv = [sys.executable, "--serve", "--host", host, "--port", str(port)]
    else:
        argv = [sys.executable, "-m", "app.cli", "serve", "--host", host, "--port", str(port)]
    env = {**os.environ, "PROXYHUB_WEB_HOST": host, "PROXYHUB_WEB_PORT": str(port)}
    try:
        child = proc.create_subprocess_detached(argv, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=str(config.ROOT))
    finally:
        log.close()
    try:
        config.ensure_config_dir()
        identity = proc.start_identity(child.pid)
        identity["port"] = port
        config.RUNTIME_PATH.write_text(json.dumps(identity), encoding="utf-8")
    except Exception:
        pass
    return _wait_server(port, 25.0)


def _load_runtime() -> dict | None:
    try:
        identity = json.loads(config.RUNTIME_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return identity if isinstance(identity, dict) else None


def _runtime_server_pid() -> int | None:
    """PID фонового сервера из runtime.json (если процесс ещё жив и это он)."""
    from .platform import proc
    try:
        identity = json.loads(config.RUNTIME_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if proc.identity_alive(identity):
        return int(identity["pid"])
    return None


def _open_panel(url: str, mode: str = "browser") -> bool:
    """Открыть панель в окне Chromium/Edge (--app) или в браузере по умолчанию.
    Возвращает True, если открыто отдельное окно (можно ждать его закрытия)."""
    from .platform import shell
    if mode in ("auto", "app"):
        chrome = shell.find_browser_app()
        if chrome:
            profile = shell.browser_profile_dir(config.CONFIG_DIR)
            argv = [
                chrome, f"--app={url}", "--class=ProxyHub", "--window-size=1280,920",
                f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                "--password-store=basic",
            ]
            try:
                from .platform import proc
                proc.create_subprocess_detached([str(a) for a in argv], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except Exception:
                pass
    shell.open_url(url)
    return False


def _window_processes(marker: str) -> list[int]:
    import psutil
    pids = []
    for p in psutil.process_iter(["cmdline"]):
        try:
            if marker in " ".join(p.info.get("cmdline") or []):
                pids.append(p.pid)
        except Exception:
            continue
    return pids


def _wait_window_close(marker: str, timeout: float = 600.0, grace: float = 3.0) -> None:
    """Ждать закрытия окна приложения: появление процесса с нашим профилем и его завершение.
    Если окно так и не появилось за grace секунд — сразу вернуться (fallback на браузер)."""
    import psutil
    deadline = time.monotonic() + timeout
    first_seen: float | None = None
    while time.monotonic() < deadline:
        pids = _window_processes(marker)
        if pids:
            first_seen = time.monotonic() if first_seen is None else first_seen
            try:
                psutil.Process(pids[0]).wait(timeout=max(1.0, deadline - time.monotonic()))
            except psutil.TimeoutExpired:
                return
            except psutil.NoSuchProcess:
                pass
            for _ in range(40):
                if not _window_processes(marker):
                    break
                time.sleep(0.25)
            return
        if first_seen is None:
            if grace <= 0:
                return
            grace -= 0.3
            if grace <= 0:
                return
        time.sleep(0.3)


async def _shutdown_backend() -> None:
    from . import core, tun
    try:
        from . import db
        db.init()
        db.set_setting("core_wanted", "0")
        db.set_setting("tun_wanted", "0")
    except Exception:
        pass
    if tun.is_installed():
        try:
            await tun.stop(quiet=True)
        except Exception as exc:
            print(f"не удалось остановить TUN: {exc}", file=sys.stderr)
    c = core.Core()
    try:
        await c.adopt()
    except Exception:
        pass
    try:
        await c.stop()
    except Exception as exc:
        print(f"не удалось остановить xray: {exc}", file=sys.stderr)


def _shutdown_backend_sync() -> None:
    try:
        asyncio.run(_shutdown_backend())
    except RuntimeError:
        t = threading.Thread(target=lambda: asyncio.run(_shutdown_backend()))
        t.start()
        t.join()


def _stop_everything() -> int:
    from .platform import proc
    _knock_panel()
    _wait_lock_released(1.5)
    _stop_panel_and_wait(proc)
    _shutdown_backend_sync()
    config.runtime_path_unlink_if_inactive()
    return 0


def _stop_server_processes() -> None:
    from .platform import proc
    # Запрещаем фоновым service/watchdog воскрешать ядро и TUN после остановки панели.
    try:
        from . import db
        db.init()
        db.set_setting("core_wanted", "0")
        db.set_setting("tun_wanted", "0")
    except Exception:
        pass
    for pid in _server_candidates(proc):
        proc.terminate_pid_sync(pid)
    try:
        config.RUNTIME_PATH.unlink(missing_ok=True)
    except OSError:
        pass


# --- команды -----------------------------------------------------------------

def cmd_install(args) -> int:
    print("ProxyHub: подготовка установки")
    print(f"  платформа: {bootstrap.platform_key()}")
    print(f"  данные:    {config.DATA_DIR}")
    print(f"  конфиг:    {config.CONFIG_DIR}")
    print(f"  ядра:      {config.CORES_DIR}")
    ok = True
    if not args.skip_cores:
        if bootstrap.cores_ready() and not args.force:
            print("  ядра уже установлены")
        else:
            print("  скачиваем ядра Xray и sing-box…")

            def progress(done, total):
                if total:
                    sys.stdout.write(f"\r    {int(done * 100 / total):3d}% ({done // 1024} КБ)")
                    sys.stdout.flush()

            try:
                bootstrap.install_cores(progress=progress, force=args.force)
                print()
            except Exception as exc:
                print(f"\n  ошибка загрузки ядер: {exc}")
                print("  можно скачать ядра вручную и выполнить: proxyhub install-cores --from-dir <каталог>")
                ok = False
        if bootstrap.cores_ready():
            for item in bootstrap.verify_cores():
                mark = "ok" if item["exists"] and item["runs"] else "нет"
                print(f"    {item['name']}: {mark} {item['version']}")
    if not args.no_shortcuts:
        if installation.shortcuts_installed() and not args.force:
            print("  ярлык уже установлен")
        elif not (os.name == "nt" or sys.platform.startswith("linux")):
            print("  ярлык не поддерживается на этой ОС")
        else:
            res = installation.setup_shortcuts()
            if res.get("ok"):
                print("  ярлык установлен: " + ", ".join(res.get("paths", [])))
            else:
                print("  ярлык не установлен: " + (res.get("error") or "не поддерживается"))
    print("Готово. Запуск: proxyhub (или `python -m app.cli run` в исходниках).")
    return 0 if ok else 1


def cmd_install_cores(args) -> int:
    if args.from_dir:
        copied = bootstrap.install_from_dir(Path(args.from_dir))
        print("Скопировано: " + (", ".join(copied) if copied else "ничего не найдено"))
        return 0 if bootstrap.cores_ready() else 1

    def progress(done, total):
        if total:
            sys.stdout.write(f"\r  {int(done * 100 / total):3d}% ({done // 1024} КБ)")
            sys.stdout.flush()

    try:
        bootstrap.install_cores(progress=progress, force=args.force, packages=args.packages or None)
    except Exception as exc:
        print(f"\nОшибка: {exc}")
        return 1
    print("\nЯдра установлены в " + str(config.CORES_DIR))
    return 0 if bootstrap.cores_ready() else 1


def _panel_running(host: str) -> bool:
    """Панель запущена: отвечает /api/state и процесс-держатель блокировки действительно существует."""
    return _server_ready(config.WEB_PORT)


def cmd_run(args) -> int:
    if args.port:
        config.WEB_PORT = args.port
    host = args.host or config.LISTEN_HOST
    mode = "browser" if args.browser else (args.window or "auto")
    if host == "0.0.0.0" and not config.DEMO and not config.PASSWORD:
        print("Предупреждение: панель доступна из локальной сети без пароля (PROXYHUB_PASSWORD).")

    # Панель уже запущена (тем же пользователем в том же каталоге данных)?
    if _panel_running(host):
        url = _url()
        if not (args.no_open or args.no_console):
            _open_panel(url, mode)
        print(f"ProxyHub уже запущен: {url}")
        return 0

    lock = InstanceLock(config.LOCK_PATH)
    if not lock.acquire():
        url = _url()
        if not (args.no_open or args.no_console):
            _open_panel(url, mode)
        print(f"ProxyHub уже запущен: {url}")
        return 0

    try:
        background = args.detach or (args.stop_on_close and not (args.no_open or args.no_console))
        if background:
            if not _spawn_server(host, config.WEB_PORT):
                print("Не удалось запустить сервер; подробности: " + str(config.SERVER_LOG))
                return 1
            if args.detach:
                print(f"ProxyHub запущен: {_url()}")
                return 0
            url = _url("127.0.0.1" if host in ("0.0.0.0", "") else host)
            if _open_panel(url, mode):
                _wait_window_close(str(config.CONFIG_DIR / "browser-profile"))
                _stop_everything()
                return 0
            return 0
        # сервер в этом процессе; окно/браузер — отдельно
        import uvicorn

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        server = _make_server(host, config.WEB_PORT)

        def opener():
            if _wait_server(config.WEB_PORT, 25.0):
                url = _url("127.0.0.1" if host in ("0.0.0.0", "") else host)
                opened = _open_panel(url, mode)
                if opened and args.stop_on_close:
                    _wait_window_close(str(config.CONFIG_DIR / "browser-profile"))
                    print("Закрыто окно — останавливаем ProxyHub")
                    try:
                        asyncio.run_coroutine_threadsafe(server.shutdown(), loop).result(timeout=15)
                    except Exception:
                        pass
                    _shutdown_backend_sync()
            else:
                print("Сервер не поднялся", file=sys.stderr)
        if not (args.no_open or args.no_console):
            threading.Thread(target=opener, daemon=True).start()
        from .platform import proc as _proc
        try:
            ident = _proc.start_identity(os.getpid())
            ident["port"] = config.WEB_PORT
            config.ensure_config_dir()
            config.RUNTIME_PATH.write_text(json.dumps(ident), encoding="utf-8")
        except Exception:
            pass
        print(f"ProxyHub запущен: {_url()}")
        loop.run_until_complete(server.serve())
        return 0
    finally:
        lock.release()


def _server_candidates(proc) -> list[int]:
    """PID процессов панели этого же приложения и каталога данных."""
    me = os.getpid()
    out: list[int] = []
    runtime_pid = _runtime_server_pid()
    if runtime_pid and runtime_pid != me:
        out.append(runtime_pid)
    if config.FROZEN:
        exe = Path(sys.executable).resolve()
        for pid in proc.find_processes(Path(sys.executable).name.lower(), ""):
            if pid == me or pid in out or "--serve" not in proc._cmdline(pid):
                continue
            try:
                if Path(proc._exe(pid)).resolve() == exe:
                    out.append(pid)
            except Exception:
                continue
    else:
        for pid in proc.find_processes("app.cli", "serve", cwd=str(config.ROOT)):
            if pid != me and pid not in out:
                out.append(pid)
        for pid in proc.find_processes("uvicorn", "app.main:app", cwd=str(config.ROOT)):
            if pid != me and pid not in out:
                out.append(pid)
        # панель, запущенная в текущем процессе (`app.cli run` без фонового сервера)
        for pid in proc.find_processes("app.cli", "run", cwd=str(config.ROOT)):
            if pid != me and pid not in out:
                out.append(pid)
    return out


def _panel_port(proc) -> int:
    port = config.WEB_PORT
    for pid in _server_candidates(proc):
        cmd = proc._cmdline(pid)
        if "--port" in cmd:
            try:
                port = int(cmd.split("--port", 1)[1].split()[0])
                break
            except (ValueError, IndexError):
                pass
    return port


def _knock_panel() -> None:
    """Попросить работающую панель завершиться: POST /api/shutdown с токеном установки."""
    from .platform import proc
    from urllib.request import Request, urlopen

    port = _panel_port(proc)
    token = ""
    try:
        token = (config.CONFIG_DIR / "shutdown.token").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    try:
        req = Request(
            f"http://127.0.0.1:{port}/api/shutdown", method="POST",
            data=b"{}", headers={"Content-Type": "application/json", "X-ProxyHub-Token": token},
        )
        with urlopen(req, timeout=2.0) as resp:
            resp.read(100)
    except Exception:
        pass


def _wait_lock_released(timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        probe = InstanceLock(config.LOCK_PATH)
        if probe.acquire():
            probe.release()
            return True
        time.sleep(0.1)
    return False


def _stop_panel_and_wait(proc) -> None:
    candidates = _server_candidates(proc)
    if not candidates:
        return
    for pid in candidates:
        proc.terminate_pid_sync(pid, timeout=5.0)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not any(proc.pid_alive(pid) for pid in candidates):
            return
        time.sleep(0.1)


def cmd_stop(args) -> int:
    # без аргументов — полная остановка; --panel — только панель
    from .platform import proc

    # Если блокировка занята, панель точно запущена — ищем её процессы и останавливаем;
    # если свободна, но кандидаты есть — тоже пробуем мягко попросить завершиться.
    lock = InstanceLock(config.LOCK_PATH)
    busy = not lock.acquire()
    if busy:
        lock.release()
    candidates = _server_candidates(proc)
    if candidates:
        _knock_panel()
        _wait_lock_released(1.5)
        # затем (или сразу, если не ответила) — принудительно завершаем процессы сервера
        _stop_panel_and_wait(proc)
    if not args.panel:
        # панель остановлена; если внутри процесса остался backend — доубиваем ядро и TUN
        _shutdown_backend_sync()
    config.runtime_path_unlink_if_inactive()
    return 0


def cmd_serve(args) -> int:
    host = args.host or config.LISTEN_HOST
    return _run_server(host, args.port or config.WEB_PORT)


def cmd_setup_tun(args) -> int:
    if args.elevated:
        return installation.setup_tun_elevated()
    if not config.DEMO and not bootstrap.cores_ready():
        print("Сначала установите ядра: proxyhub install-cores")
        return 1
    result = installation.setup_tun()
    if result.get("ok"):
        print(result.get("message") or "TUN настроен")
        return 0
    print(result.get("error") or result.get("message") or "Не удалось настроить TUN")
    return 1


def cmd_shortcuts(args) -> int:
    res = installation.setup_shortcuts()
    if res.get("ok"):
        print("Ярлык установлен: " + ", ".join(res.get("paths", [])))
        return 0
    print(res.get("error") or "не удалось установить ярлык")
    return 1


def cmd_doctor(args) -> int:
    checks = installation.doctor()
    bad = 0
    for c in checks:
        print(("ok  " if c["ok"] else "!!  ") + c["name"] + (f": {c['detail']}" if c.get("detail") else ""))
        if not c["ok"]:
            bad += 1
    return 0 if bad == 0 else 1


def cmd_uninstall(args) -> int:
    res = installation.uninstall(remove_data=args.purge, elevated=args.elevated)
    from . import tun
    if not args.elevated and (os.name == "nt" or tun.is_installed()):
        from .platform import shell
        argv = [*shell.current_entrypoint(), "uninstall", "--elevated"] + (["--purge"] if args.purge else [])
        try:
            rc, out, err = asyncio.run(shell.elevated(argv, timeout=90))
        except RuntimeError:
            rc, out, err = 1, "", "не удалось запросить права"
        if rc != 0:
            print("Системные части не удалены: " + (err or out or f"код {rc}"))
    if res["removed"]:
        print("Удалено: " + ", ".join(res["removed"]))
    else:
        print("Нечего удалять")
    return 0


def cmd_status(args) -> int:
    print(json.dumps(installation.integrity(), ensure_ascii=False, indent=2))
    return 0


def _add_run_args(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--host", help="адрес панели (по умолчанию 127.0.0.1; 0.0.0.0 — доступ из LAN)")
    sp.add_argument("--port", type=int, help="порт панели")
    sp.add_argument("--no-open", action="store_true", help="не открывать окно/браузер")
    sp.add_argument("--no-console", action="store_true", help=argparse.SUPPRESS)
    sp.add_argument("--browser", action="store_true", help="открыть в браузере, а не в отдельном окне")
    sp.add_argument("--window", choices=["auto", "app", "browser"], help="способ открытия")
    sp.add_argument("--detach", action="store_true", help="запустить сервер в фоне без окна")
    sp.add_argument("--stop-on-close", action="store_true", help="остановить всё при закрытии окна")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="proxyhub", description="ProxyHub — локальный прокси-клиент и панель")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("install", help="установить ядра, ярлык и подготовить каталоги")
    sp.add_argument("--no-shortcuts", action="store_true")
    sp.add_argument("--skip-cores", action="store_true")
    sp.add_argument("--force", action="store_true", help="скачать ядра заново")
    sp.set_defaults(func=cmd_install)

    sp = sub.add_parser("install-cores", help="скачать (или скопировать) ядра Xray и sing-box")
    sp.add_argument("--from-dir", help="скопировать готовые файлы из каталога без сети")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--packages", nargs="*", help="xray и/или singbox")
    sp.set_defaults(func=cmd_install_cores)

    sp = sub.add_parser("run", help="запустить панель")
    _add_run_args(sp)
    sp.set_defaults(func=cmd_run)

    sp = sub.add_parser("serve", help="(служебная) запустить сервер без окна")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("stop", help="остановить панель, Xray и TUN")
    sp.add_argument("--panel", action="store_true", help="остановить только панель")
    sp.set_defaults(func=cmd_stop)

    sp = sub.add_parser("setup-tun", help="настроить TUN (однократно, с правами администратора)")
    sp.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    sp.set_defaults(func=cmd_setup_tun)

    sp = sub.add_parser("shortcuts", help="создать ярлык приложения")
    sp.set_defaults(func=cmd_shortcuts)

    sp = sub.add_parser("doctor", help="диагностика установки")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("uninstall", help="удалить ярлыки, TUN и (с --purge) данные")
    sp.add_argument("--purge", action="store_true", help="удалить также данные и настройки")
    sp.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    sp.set_defaults(func=cmd_uninstall)

    sp = sub.add_parser("status", help="показать состояние установки (JSON)")
    sp.set_defaults(func=cmd_status)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if not argv or (argv[0].startswith("-") and not config.FROZEN):
        if not argv:
            if config.FROZEN and not config.DEMO:
                argv = ["run"]
            else:
                parser.print_help()
                return 0
        # прямой запуск как сервера (uvicorn-совместимость для старых скриптов):
        # uvicorn app.main:app --host ... --port ... → serve
        parser.error("используйте подкоманду: proxyhub run")
    if config.FROZEN and argv[0].startswith("-"):
        run_parser = argparse.ArgumentParser(prog="proxyhub")
        _add_run_args(run_parser)
        run_parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
        args = run_parser.parse_args(argv)
        if args.serve:
            return _run_server(args.host or config.LISTEN_HOST, args.port or config.WEB_PORT)
        if getattr(args, "no_console", False):
            args.no_open = True
        return cmd_run(args)
    args = parser.parse_args(argv)
    if getattr(args, "no_console", False):
        args.no_open = True
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
