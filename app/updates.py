"""Проверка опубликованных релизов ProxyHub."""
import asyncio
import json
import re
import time

import httpx

from . import config, db, installation

RELEASES = "https://github.com/Canfly/proxyhub/releases"
_LATEST = "https://api.github.com/repos/Canfly/proxyhub/releases/latest"
_MANIFEST = "proxyhub-components.json"
_CHECK_INTERVAL = 86400
_CHECK_LOCK = asyncio.Lock()


def _version(value: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})", value, re.ASCII)
    return tuple(map(int, match.groups())) if match else None


def state() -> dict:
    return {
        "enabled": db.get_setting("updates_enabled", "1") == "1",
        **json.loads(db.get_setting("updates_result", "{}")),
    }


async def _fetch() -> dict:
    async with httpx.AsyncClient(
        timeout=5, follow_redirects=True, headers={"Accept": "application/vnd.github+json"},
    ) as client:
        response = await client.get(_LATEST)
        if response.status_code == 404:
            return {"status": "no_release"}
        response.raise_for_status()
        release = response.json()
        tag = release.get("tag_name", "")
        version = _version(tag)
        installed = _version(installation.PACKAGE_VERSION)
        if not version or not installed or release.get("draft") or release.get("prerelease"):
            return {"status": "error"}
        components = {}
        if any(asset.get("name") == _MANIFEST for asset in release.get("assets", [])):
            try:
                # The URL is constructed from the validated tag and the pinned repository.
                manifest = await client.get(f"{RELEASES}/download/{tag}/{_MANIFEST}")
                manifest.raise_for_status()
                for name, value in manifest.json().items():
                    if name in ("xray", "sing-box") and isinstance(value, str) and re.fullmatch(r"[0-9][0-9.]{0,20}", value):
                        components[name] = value
            except (httpx.HTTPError, ValueError, AttributeError):
                pass
        return {
            "status": "available" if version > installed else "current",
            "version": tag.removeprefix("v"),
            "url": f"{RELEASES}/tag/{tag}",
            "notes": str(release.get("body") or "")[:1200],
            "components": components,
        }


async def check(*, manual: bool = False) -> dict:
    if config.DEMO:
        return {**state(), "status": "demo"}
    async with _CHECK_LOCK:
        current = state()
        now = int(time.time())
        if not manual and (not current["enabled"] or now - current.get("checked_at", 0) < _CHECK_INTERVAL):
            return current
        db.set_setting("updates_result", json.dumps({
            **{key: value for key, value in current.items() if key != "enabled"},
            "checked_at": now,
        }))
        try:
            async with asyncio.timeout(12):
                result = await _fetch()
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, TimeoutError):
            result = {"status": "error"}
        result["checked_at"] = now
        db.set_setting("updates_result", json.dumps(result))
        return state()
