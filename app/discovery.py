import asyncio
import shutil

from . import config, db, pac


class Discovery:
    """Объявляет ProxyHub в LAN через Avahi/mDNS (Bonjour).

    Публикует:
      - A-запись proxyhub.local -> LAN-IP этой машины;
      - DNS-SD сервис ProxyHub (_http._tcp, порт панели) с TXT:
        path (PAC), wpad (/wpad.dat), http/socks порты прокси.
    """

    HOST = "proxyhub.local"
    SERVICE = "ProxyHub"
    SERVICE_TYPE = "_http._tcp"

    def __init__(self):
        self.procs: list[asyncio.subprocess.Process] = []
        self._active = False

    @property
    def active(self) -> bool:
        return bool(self.procs) and all(p.returncode is None for p in self.procs)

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
        binary = shutil.which("avahi-publish")
        if not binary:
            return
        ip = pac.lan_ip()
        if not ip or ip.startswith("127."):
            return
        try:
            p_addr = await asyncio.create_subprocess_exec(
                binary, "-a", "-R", self.HOST, ip,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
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
            return
        self.procs = [p_addr, p_srv]
        await asyncio.sleep(0.3)
        if self.active:
            db.add_event(
                "info",
                f"mDNS: объявлен {self.HOST} ({ip}) и сервис {self.SERVICE} на порту {config.WEB_PORT}",
            )
        else:
            await self.stop()

    async def stop(self) -> None:
        procs, self.procs = self.procs, []
        for p in procs:
            if p.returncode is None:
                p.terminate()
        for p in procs:
            try:
                await asyncio.wait_for(p.wait(), timeout=2)
            except asyncio.TimeoutError:
                if p.returncode is None:
                    p.kill()
        self._active = False
