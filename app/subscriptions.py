import base64
import binascii
import json
import platform
import uuid
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from . import config

HAPP_UA = "Happ/2.0"
WARN_MARKERS = ("не поддерживает", "Используйте приложение", "⚠")


def get_hwid() -> str:
    from . import db
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if config.HWID_FILE.exists():
        value = config.HWID_FILE.read_text().strip()
        if value:
            db.secure_path(config.HWID_FILE)
            return value
    hwid = str(uuid.uuid4())
    config.HWID_FILE.write_text(hwid)
    db.secure_path(config.HWID_FILE)
    return hwid


def is_remote_url(value: str) -> bool:
    low = (value or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def fetch_subscription(url: str, timeout: float = 25.0) -> list[dict]:
    if not is_remote_url(url):
        # одиночная ссылка vless://…, список строк, base64 или JSON-конфиг Xray
        return parse_subscription(url)
    headers = {
        "User-Agent": HAPP_UA,
        "x-hwid": get_hwid(),
        "x-device-os": "Linux",
        "x-ver-os": platform.release(),
        "x-device-model": "PC",
    }
    r = httpx.get(url, timeout=timeout, follow_redirects=True, headers=headers)
    if r.status_code >= 400:
        raise ValueError(f"сервер подписки ответил {r.status_code}")
    return parse_subscription(r.text)


def parse_subscription(text: str) -> list[dict]:
    text = (text or "").strip()
    if not text:
        raise ValueError("пустой ответ подписки")

    if text[0] in "{[":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if data is not None:
            configs = [data] if isinstance(data, dict) else data
            if isinstance(configs, list) and configs and isinstance(configs[0], dict) and "outbounds" in configs[0]:
                return _parse_xray_configs(configs)

    if text.lstrip().startswith("<"):
        raise ValueError("подписка вернула HTML вместо конфига (нужны заголовки клиента)")

    lines = text.splitlines()
    if len(lines) == 1 and "://" not in text:
        try:
            raw = base64.b64decode(text + "=" * (-len(text) % 4)).decode("utf-8", "replace")
            lines = raw.splitlines()
        except (binascii.Error, ValueError):
            pass

    nodes = []
    for line in lines:
        line = line.strip()
        if "://" not in line:
            continue
        try:
            node = parse_uri(line)
        except Exception:
            node = None
        if node:
            nodes.append(node)
    if not nodes:
        raise ValueError("в ответе подписки не найдено ни одного узла")
    return nodes


def _parse_xray_configs(configs: list[dict]) -> list[dict]:
    nodes: list[dict] = []
    warnings: list[str] = []
    seen: set[tuple] = set()
    used_tags: set[str] = set()

    for cfg in configs:
        remarks = (cfg.get("remarks") or "").strip()
        outbounds = [
            ob for ob in (cfg.get("outbounds") or [])
            if ob.get("protocol") not in ("freedom", "blackhole", "dns", "loopback", "api")
        ]
        low = remarks.lower()
        if not outbounds or any(m.lower() in low for m in WARN_MARKERS):
            if remarks:
                warnings.append(remarks)
            continue

        for ob in outbounds:
            tag = (ob.get("tag") or "").strip() or f"node-{len(nodes) + 1}"
            server, port = _outbound_addr(ob)
            key = (server, port, tag)
            if key in seen:
                continue
            seen.add(key)
            base, n = tag, 2
            while tag in used_tags:
                tag = f"{base} #{n}"
                n += 1
            used_tags.add(tag)
            outbound = dict(ob)
            outbound["tag"] = tag
            nodes.append({
                "tag": tag,
                "protocol": ob.get("protocol"),
                "server": server,
                "port": port,
                "outbound": outbound,
            })

    if not nodes and warnings:
        raise ValueError("провайдер вернул сообщение вместо узлов: " + "; ".join(warnings))
    if not nodes:
        raise ValueError("в конфиге нет узлов")
    return nodes


def _outbound_addr(ob: dict) -> tuple[str | None, int | None]:
    settings = ob.get("settings") or {}
    if isinstance(settings.get("vnext"), list) and settings["vnext"]:
        v = settings["vnext"][0]
        return v.get("address"), v.get("port")
    if isinstance(settings.get("servers"), list) and settings["servers"]:
        s = settings["servers"][0]
        return s.get("address"), s.get("port")
    return None, None


# --- URI -> Xray outbound --------------------------------------------------

def parse_uri(uri: str) -> dict | None:
    scheme = uri.split("://", 1)[0].lower()
    handler = {
        "vmess": _vmess,
        "vless": _vless,
        "trojan": _trojan,
        "ss": _ss,
    }.get(scheme)
    return handler(uri) if handler else None


def _stream_settings(net, security, sni, fp, host, path, mode=None, reality=None, insecure=False):
    net = (net or "tcp").lower()
    if net in ("splithttp",):
        net = "xhttp"
    ss: dict = {"network": net}
    sec = (security or "none").lower()
    if sec == "reality":
        ss["security"] = "reality"
        ss["realitySettings"] = {
            "serverName": sni or "",
            "fingerprint": fp or "chrome",
            "publicKey": (reality or {}).get("pbk", ""),
            "shortId": (reality or {}).get("sid", ""),
            "spiderX": (reality or {}).get("spx", ""),
        }
    elif sec in ("tls", "xtls"):
        ss["security"] = "tls"
        ts: dict = {"serverName": sni or "", "allowInsecure": insecure}
        if fp:
            ts["fingerprint"] = fp
        ss["tlsSettings"] = ts

    if net == "ws":
        w: dict = {"path": path or "/"}
        if host:
            w["headers"] = {"Host": host}
        ss["wsSettings"] = w
    elif net == "grpc":
        ss["grpcSettings"] = {"serviceName": path or ""}
    elif net in ("h2", "http"):
        ss["httpSettings"] = {"path": path or "/", "host": [host] if host else []}
    elif net == "httpupgrade":
        ss["httpupgradeSettings"] = {"path": path or "/", "host": host or ""}
    elif net == "xhttp":
        x: dict = {"path": path or "/", "mode": mode or "auto"}
        if host:
            x["host"] = host
        ss["xhttpSettings"] = x
    return ss


def _vless(uri: str) -> dict:
    p = urlparse(uri)
    q = parse_qs(p.query)
    server = p.hostname or ""
    port = p.port or 443
    tag = unquote(p.fragment) or f"{server}:{port}"
    security = (q.get("security") or ["none"])[0]
    net = (q.get("type") or ["tcp"])[0]
    path = unquote(q["path"][0]) if q.get("path") else None
    if net == "grpc":
        path = (q.get("serviceName") or [None])[0] or path
    reality = None
    if security == "reality":
        reality = {
            "pbk": (q.get("pbk") or [""])[0],
            "sid": (q.get("sid") or [""])[0],
            "spx": (q.get("spx") or [""])[0],
        }
    ss = _stream_settings(
        net, security,
        (q.get("sni") or [server])[0],
        (q.get("fp") or [None])[0],
        (q.get("host") or [None])[0],
        path,
        (q.get("mode") or [None])[0],
        reality=reality,
        insecure=(q.get("allowInsecure") or ["0"])[0] == "1",
    )
    out = {
        "tag": tag,
        "protocol": "vless",
        "settings": {"vnext": [{
            "address": server,
            "port": port,
            "users": [{
                "id": unquote(p.username or ""),
                "encryption": "none",
                "flow": (q.get("flow") or [""])[0],
            }],
        }]},
        "streamSettings": ss,
    }
    return {"tag": tag, "protocol": "vless", "server": server, "port": port, "outbound": out}


def _vmess(uri: str) -> dict:
    raw = uri[8:]
    data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    server = data["add"]
    port = int(data["port"])
    tag = data.get("ps") or f"{server}:{port}"
    ss = _stream_settings(
        data.get("net"),
        "tls" if data.get("tls") not in (None, "", "none") else "none",
        data.get("sni") or data.get("host") or server,
        data.get("fp"),
        data.get("host"),
        data.get("path"),
    )
    out = {
        "tag": tag,
        "protocol": "vmess",
        "settings": {"vnext": [{
            "address": server,
            "port": port,
            "users": [{
                "id": data["id"],
                "alterId": int(data.get("aid") or 0),
                "security": data.get("scy") or "auto",
            }],
        }]},
        "streamSettings": ss,
    }
    return {"tag": tag, "protocol": "vmess", "server": server, "port": port, "outbound": out}


def _trojan(uri: str) -> dict:
    p = urlparse(uri)
    q = parse_qs(p.query)
    server = p.hostname or ""
    port = p.port or 443
    tag = unquote(p.fragment) or f"{server}:{port}"
    ss = _stream_settings(
        (q.get("type") or ["tcp"])[0],
        "tls",
        (q.get("sni") or q.get("peer") or [server])[0],
        (q.get("fp") or [None])[0],
        (q.get("host") or [None])[0],
        unquote(q["path"][0]) if q.get("path") else None,
        insecure=(q.get("allowInsecure") or ["0"])[0] == "1",
    )
    out = {
        "tag": tag,
        "protocol": "trojan",
        "settings": {"servers": [{
            "address": server,
            "port": port,
            "password": unquote(p.username or ""),
        }]},
        "streamSettings": ss,
    }
    return {"tag": tag, "protocol": "trojan", "server": server, "port": port, "outbound": out}


def _ss(uri: str) -> dict:
    body = uri[5:]
    frag = ""
    if "#" in body:
        body, frag = body.split("#", 1)
    if "?" in body:
        body = body.split("?", 1)[0]

    if "@" in body:
        userinfo, hostport = body.rsplit("@", 1)
        try:
            decoded = base64.b64decode(userinfo + "=" * (-len(userinfo) % 4)).decode()
            method, password = decoded.split(":", 1)
        except Exception:
            method, password = unquote(userinfo).split(":", 1)
    else:
        decoded = base64.b64decode(body + "=" * (-len(body) % 4)).decode()
        userinfo, hostport = decoded.rsplit("@", 1)
        method, password = userinfo.split(":", 1)

    host, port = hostport.rsplit(":", 1)
    port = int(port)
    tag = unquote(frag) or f"{host}:{port}"
    out = {
        "tag": tag,
        "protocol": "shadowsocks",
        "settings": {"servers": [{
            "address": host,
            "port": port,
            "method": method,
            "password": password,
        }]},
    }
    return {"tag": tag, "protocol": "shadowsocks", "server": host, "port": port, "outbound": out}
