"""Генерация PAC-файла для других клиентов (браузеры, мобильные, устройства в LAN)."""
import re
import socket

from . import config

_HOST_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)

# Домены, которые уходят через прокси в режиме "telegram"
VPN_DOMAINS = [
    "telegram.org",
    "telegram.me",
    "telegram.space",
    "telegram-cdn.org",
    "cdn-telegram.org",
    "t.me",
    "telegram.dog",
    "telesco.pe",
    "telegra.ph",
    "graph.org",
    "tg.dev",
    "tdesktop.com",
    "desktop.telegram.org",
]

PAC_MODES = ("all", "telegram")

# интерфейсы, которые не считаются LAN-адресом машины
_SKIP_IFACES = ("lo", "proxyhub", "tun", "docker", "veth", "br-", "virbr")


def _is_skipped(name: str) -> bool:
    return any(name.startswith(p) for p in _SKIP_IFACES)


def _lan_ip() -> str | None:
    """Найти LAN-IP машины: сначала по /proc/net/route (не требует root),
    затем fallback через UDP-сокет, игнорируя TUN/loopback."""
    try:
        with open("/proc/net/route", encoding="utf-8") as f:
            lines = f.read().splitlines()[1:]
        for line in lines:
            parts = line.split()
            if len(parts) < 2:
                continue
            iface, dest, gateway, flags = parts[0], parts[1], parts[2], parts[3]
            if int(flags, 16) & 0x1 == 0:  # RTF_UP
                continue
            if dest != "00000000":  # default route
                continue
            if _is_skipped(iface):
                continue
            ip = _iface_ipv4(iface)
            if ip:
                return ip
    except (OSError, ValueError):
        pass
    try:
        for fam, _, _, _, addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = addr[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def _iface_ipv4(iface: str) -> str | None:
    """IPv4 адрес интерфейса через ioctl SIOCGIFADDR (без root)."""
    import fcntl
    import struct
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            packed = struct.pack("256s", iface[:15].encode())
            res = fcntl.ioctl(s.fileno(), 0x8915, packed)  # SIOCGIFADDR
            return socket.inet_ntoa(res[20:24])
        finally:
            s.close()
    except OSError:
        return None


def lan_ip() -> str:
    if config.DEMO:
        return "192.0.2.1"
    return _lan_ip() or config.LISTEN_HOST


def proxy_host(host: str | None = None) -> str:
    """Адрес прокси, который попадёт в PAC: явный, из env или LAN-IP."""
    h = host.strip() if host else (config.PROXY_HOST or lan_ip())
    if not _HOST_RE.match(h):
        raise ValueError("некорректный адрес прокси для PAC")
    return h


def build_pac(mode: str = "all", host: str | None = None) -> str:
    """Вернуть текст PAC-файла.

    mode='all'      — всё, кроме локальных адресов, идёт через прокси
    mode='telegram' — только домены Telegram, остальное напрямую
    """
    if mode not in PAC_MODES:
        raise ValueError(f"неизвестный режим PAC: {mode}")
    h = proxy_host(host)
    proxy = f"PROXY {h}:{config.HTTP_PORT}; SOCKS5 {h}:{config.SOCKS_PORT}"

    if mode == "telegram":
        rules = " ||\n      ".join(
            f"shExpMatch(host, '*.{d}') || host === '{d}'" for d in VPN_DOMAINS
        )
        match = f"""
  if ({rules})
    return '{proxy}';
"""
    else:
        match = f"""
  return '{proxy}';
"""

    return f"""// ProxyHub PAC ({mode})
function FindProxyForURL(url, host) {{
  host = host.toLowerCase();
  if (isPlainHostName(host) || host === 'localhost' ||
      shExpMatch(host, '*.local') || shExpMatch(host, '*.lan') ||
      shExpMatch(host, '127.*') || shExpMatch(host, '10.*') ||
      shExpMatch(host, '169.254.*') || shExpMatch(host, '192.168.*') ||
      shExpMatch(host, '172.16.*') || shExpMatch(host, '172.17.*') ||
      shExpMatch(host, '172.18.*') || shExpMatch(host, '172.19.*') ||
      shExpMatch(host, '172.2?.*') || shExpMatch(host, '172.3[01].*') ||
      host === '::1' || shExpMatch(host, 'fc*:*') || shExpMatch(host, 'fd*:*') ||
      shExpMatch(host, 'fe80:*'))
    return 'DIRECT';
{match}
  return 'DIRECT';
}}
"""
