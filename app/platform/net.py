"""Сетевые утилиты: LAN-IP, проверка портов, ожидание готовности HTTP."""
import ipaddress
import socket
import time
from urllib.request import Request, urlopen

_SKIP_IFACES = ("lo", "loopback", "proxyhub", "tun", "docker", "veth", "br-", "virbr", "vmnet", "utun", "tailscale", "zerotier", "vethernet")


def _is_skipped(name: str) -> bool:
    low = name.lower()
    return any(low.startswith(p) for p in _SKIP_IFACES)


def _site_ipv4(iface: str) -> str | None:
    try:
        import psutil
    except Exception:
        return None
    try:
        addrs = psutil.net_if_addrs().get(iface, [])
    except Exception:
        return None
    for addr in addrs:
        if addr.family != socket.AF_INET:
            continue
        try:
            ip = ipaddress.IPv4Address(addr.address)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        return str(ip)
    return None


def _default_routes() -> list[str]:
    """Имена интерфейсов с маршрутом по умолчанию (Linux: /proc/net/route, иначе psutil)."""
    iface_ips: list[str] = []
    try:
        import psutil
        stats = psutil.net_if_stats()
        # интерфейсы с default-маршрутом на Windows: используем UDP-трюк ниже
        _ = stats
    except Exception:
        pass
    try:
        with open("/proc/net/route", encoding="utf-8") as f:
            lines = f.read().splitlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) < 2:
                continue
            iface, dest, gateway, flags = parts[0], parts[1], parts[2], parts[3]
            try:
                if int(flags, 16) & 0x1 == 0 or dest != "00000000":
                    continue
            except ValueError:
                continue
            if _is_skipped(iface):
                continue
            ip = _site_ipv4(iface)
            if ip:
                iface_ips.append(ip)
    except (OSError, ValueError):
        pass
    return iface_ips


def _udp_route_ip() -> str | None:
    """Адрес интерфейса, через который система пошла бы наружу (без отправки пакетов)."""
    for target in (("8.8.8.8", 80), ("1.1.1.1", 80), ("10.255.255.255", 1)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(target)
                ip = s.getsockname()[0]
            finally:
                s.close()
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
        except OSError:
            continue
    return None


def lan_ipv4() -> str | None:
    for ip in _default_routes():
        return ip
    ip = _udp_route_ip()
    if ip:
        return ip
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except OSError:
        pass
    return None


def port_free(host: str, port: int) -> bool:
    """Проверить, можно ли занять порт на указанном адресе."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        # на Windows SO_REUSEADDR позволяет занять занятый порт — не ставим его
        if not _is_windows():
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _is_windows() -> bool:
    import os
    return os.name == "nt"


def busy_ports(host: str, ports: list[int]) -> list[int]:
    return [p for p in ports if not port_free(host, p)]


def wait_http(url: str, timeout: float = 20.0, headers: dict | None = None) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            req = Request(url, headers=headers or {})
            with urlopen(req, timeout=1.5) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            time.sleep(0.25)
    return False
