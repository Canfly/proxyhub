import asyncio
import re
import shutil

from . import config, db, pac


class Discovery:
    """Объявляет ProxyHub в LAN через Avahi/mDNS (Bonjour).

    Публикует:
      - A-запись proxyhub.local -> LAN-IP этой машины;
      - DNS-SD сервис ProxyHub (_http._tcp, порт панели) с TXT:
        path (PAC), wpad (/wpad.dat), http/socks порты прокси.

    Если при старте панели сеть/Avahi ещё не готовы (типично после
    перезагрузки), публикация повторяется в фоне каждые 5 секунд.
    Если объявление уже сделано другим процессом (например, avahi-publish
    из скрипта), панель его подхватывает и не дублирует.
    """

    HOST = "proxyhub.local"
    SERVICE = "ProxyHub"
    SERVICE_TYPE = "_http._tcp"

    def __init__(self):
        self.procs: list[asyncio.subprocess.Process] = []
        self.task: asyncio.Task | None = None
        self.ip: str | None = None
        self.external = False

    @property
    def own_active(self) -> bool:
        return bool(self.procs) and all(p.returncode is None for p in self.procs)

    @property
    def active(self) -> bool:
        return self.own_active or self.external

    def status(self) -> dict:
        return {
            "active": self.active,
            "host": self.HOST,
            "service": self.SERVICE,
            "type": self.SERVICE_TYPE,
        }

    async def start(self) -> None:
        await self.stop()
        if config.DEMO:
            return
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None
        await self._stop_procs()
        self.external = False

    async def _stop_procs(self) -> None:
        procs, self.procs = self.procs, []
        self.ip = None
        for p in procs:
            if p.returncode is None:
                p.terminate()
        for p in procs:
            try:
                await asyncio.wait_for(p.wait(), timeout=2)
            except asyncio.TimeoutError:
                if p.returncode is None:
                    p.kill()

    async def _loop(self) -> None:
        while True:
            try:
                await self._ensure()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                db.add_event("warn", f"mDNS: {exc}")
            await asyncio.sleep(5)

    async def _ensure(self) -> None:
        ip = pac.lan_ip()
        if self.own_active and self.ip == ip:
            self.external = False
            return
        if not ip or ip.startswith("127."):
            return
        if await self._external_ok(ip):
            if not self.external:
                db.add_event("info", f"mDNS: найдено активное объявление {self.HOST} / {self.SERVICE}")
            self.external = True
            return
        self.external = False

        binary = shutil.which("avahi-publish")
        if not binary:
            return
        if self.procs:
            await self._stop_procs()
        try:
            p_addr = await asyncio.create_subprocess_exec(
                binary, "-a", "-R", self.HOST, ip,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            return
        try:
            p_srv = await asyncio.create_subprocess_exec(
                binary, "-s", "-H", self.HOST, self.SERVICE, self.SERVICE_TYPE,
                str(config.WEB_PORT),
                "path=/pac?mode=all",
                "wpad=/wpad.dat",
                f"http={config.HTTP_PORT}",
                f"socks={config.SOCKS_PORT}",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            p_addr.terminate()
            return
        self.procs = [p_addr, p_srv]
        self.ip = ip
        await asyncio.sleep(0.4)
        if self.own_active:
            db.add_event(
                "info",
                f"mDNS: объявлен {self.HOST} ({ip}) и сервис {self.SERVICE} на порту {config.WEB_PORT}",
            )
        else:
            await self._stop_procs()

    async def _run(self, cmd: list[str]) -> tuple[int, str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=3)
            return proc.returncode or 0, out.decode("utf-8", "replace")
        except Exception:
            return 1, ""

    async def _external_ok(self, ip: str) -> bool:
        if not shutil.which("avahi-resolve") or not shutil.which("avahi-browse"):
            return False
        rc, out = await self._run(["avahi-resolve", "-n", self.HOST])
        if rc != 0 or not re.search(rf"^{re.escape(self.HOST)}\s+{re.escape(ip)}\s*$", out, re.M):
            return False
        rc, out = await self._run(["avahi-browse", "-rt", self.SERVICE_TYPE])
        if rc != 0:
            return False
        return f"hostname = [{self.HOST}]" in out and f"port = [{config.WEB_PORT}]" in out
