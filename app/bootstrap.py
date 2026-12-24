"""Загрузка ядер Xray/sing-box по закреплённому манифесту packaging/versions.json."""
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import httpx

from . import config


def platform_key() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "linux":
        arch = "arm64" if machine in ("aarch64", "arm64") else "amd64"
        return f"linux-{arch}"
    if system == "windows":
        return "windows-amd64" if machine in ("amd64", "x86_64", "x64") else "windows-arm64"
    return f"{system}-{machine}"


def load_manifest(manifest: Path | None = None) -> dict:
    path = manifest or (config.PACKAGING_DIR / "versions.json")
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "packages" not in data:
        raise ValueError("некорректный манифест ядер")
    return data


def _expected_files(key: str, pkg: dict) -> list[tuple[str, str]]:
    """Список (имя файла в каталоге ядер, путь внутри архива)."""
    plat = pkg["platforms"].get(key)
    if not plat:
        raise RuntimeError(f"ядра для платформы {key} не предусмотрены")
    files = [(plat["binary"], plat["member"])]
    for extra in plat.get("extra", []):
        files.append((extra["name"], extra["member"]))
    return files


def _extract(archive: Path, dest: Path, members: dict[str, str], exe_names: set[str]) -> None:
    suffix = archive.name.lower()
    if suffix.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            for out_name, member in members.items():
                if member not in names:
                    raise RuntimeError(f"в архиве нет {member}")
                target = dest / out_name
                with zf.open(member) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    elif suffix.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive, "r:gz") as tf:
            names = {m.name.lstrip("./"): m for m in tf.getmembers()}
            for out_name, member in members.items():
                m = names.get(member.lstrip("./"))
                if m is None:
                    raise RuntimeError(f"в архиве нет {member}")
                target = dest / out_name
                with tf.extractfile(m) as src, target.open("wb") as dst:
                    if src is None:
                        raise RuntimeError(f"не удалось извлечь {member}")
                    shutil.copyfileobj(src, dst)
    else:
        raise RuntimeError("неизвестный формат архива")
    for name in exe_names:
        p = dest / name
        if p.exists() and os.name != "nt":
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _download(client: httpx.Client, url: str, dest: Path, sha256: str, progress=None) -> None:
    h = hashlib.sha256()
    with client.stream("GET", url) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0) or None
        done = 0
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(65536):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if h.hexdigest().lower() != sha256.lower():
        raise RuntimeError(f"не сходится SHA-256 для {url.split('/')[-1]}")


def _is_binary(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1024:
        return False
    if os.name != "nt":
        return bool(path.stat().st_mode & stat.S_IXUSR)
    return True


def core_files_present(core_dir: Path | None = None) -> dict:
    """Какие файлы из манифеста уже есть в каталоге и запускаются ли бинарники."""
    core_dir = Path(core_dir or config.CORES_DIR)
    result = {"core": False, "singbox": False, "assets": False}
    try:
        manifest = load_manifest()
    except Exception:
        result["core"] = Path(config.CORE_BIN).exists()
        result["singbox"] = Path(config.SINGBOX_BIN).exists()
        result["assets"] = (Path(config.ASSET_DIR) / "geoip.dat").exists()
        return result
    key = platform_key()
    try:
        plat = manifest["packages"]["xray"]["platforms"][key]
        result["core"] = _is_binary(core_dir / plat["binary"])
        result["assets"] = all((core_dir / e["name"]).exists() for e in plat.get("extra", []))
    except Exception:
        pass
    try:
        plat = manifest["packages"]["singbox"]["platforms"][key]
        result["singbox"] = _is_binary(core_dir / plat["binary"])
    except Exception:
        pass
    return result


def cores_ready(core_dir: Path | None = None) -> bool:
    files = core_files_present(core_dir)
    return files["core"] and files["singbox"] and files["assets"]


def install_cores(
    core_dir: Path | None = None,
    *,
    progress=None,
    manifest: Path | None = None,
    timeout: float = 180.0,
    packages: list[str] | None = None,
    force: bool = False,
) -> dict:
    """Скачать, проверить и распаковать ядра. Возвращает отчёт по пакетам."""
    core_dir = Path(core_dir or config.CORES_DIR)
    core_dir.mkdir(parents=True, exist_ok=True)
    data = load_manifest(manifest)
    key = platform_key()
    names = packages or list(data["packages"].keys())
    report: dict = {"platform": key, "dir": str(core_dir), "installed": []}
    with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "ProxyHub"}) as client:
        for name in names:
            pkg = data["packages"][name]
            pairs = _expected_files(key, pkg)
            exe_names = {out for out, _ in pairs if out.endswith((".exe", "")) and out_name_is_binary(out, pkg)}
            if not force and all((core_dir / out).exists() for out, _ in pairs):
                report["installed"].append({"name": name, "skipped": True})
                continue
            plat = pkg["platforms"][key]
            with tempfile.TemporaryDirectory(prefix="proxyhub-core-") as tmp:
                archive = Path(tmp) / plat["archive_name"]
                _download(client, plat["url"], archive, plat["sha256"], progress)
                members = {out: member for out, member in pairs}
                _extract(archive, core_dir, members, exe_names)
            report["installed"].append({"name": name, "skipped": False})
    return report


def out_name_is_binary(out: str, pkg: dict) -> bool:
    """Расширения, которым нужен +x (всё, кроме dll/dat)."""
    low = out.lower()
    return not low.endswith((".dll", ".dat", ".txt", ".md"))


def verify_cores(core_dir: Path | None = None, run_binaries: bool = True) -> list[dict]:
    """Проверить наличие и запуск ядер (для doctor)."""
    core_dir = Path(core_dir or config.CORES_DIR)
    out = []
    for name, rel, args in (
        ("xray", config.CORE_BIN, ["version"]),
        ("sing-box", config.SINGBOX_BIN, ["version"]),
    ):
        p = Path(rel)
        item = {"name": name, "path": str(p), "exists": p.exists(), "runs": False, "version": ""}
        if p.exists() and run_binaries:
            try:
                r = subprocess.run([str(p), *args], capture_output=True, text=True, timeout=10,
                                   env={**os.environ, "XRAY_LOCATION_ASSET": config.ASSET_DIR})
                item["runs"] = r.returncode == 0
                item["version"] = (r.stdout or r.stderr).splitlines()[0].strip() if (r.stdout or r.stderr) else ""
            except Exception as exc:
                item["version"] = f"ошибка запуска: {exc}"
        out.append(item)
    for asset in ("geoip.dat", "geosite.dat"):
        p = core_dir / asset
        out.append({"name": asset, "path": str(p), "exists": p.exists(), "runs": p.exists(), "version": "" if p.exists() else "нет файла"})
    if os.name == "nt":
        p = core_dir / "wintun.dll"
        out.append({"name": "wintun.dll", "path": str(p), "exists": p.exists(), "runs": p.exists(), "version": "" if p.exists() else "нужен для TUN"})
    return out


def install_from_dir(source: Path, core_dir: Path | None = None) -> list[str]:
    """Скопировать готовые ядра из каталога вручную (офлайн-режим)."""
    source = Path(source)
    core_dir = Path(core_dir or config.CORES_DIR)
    core_dir.mkdir(parents=True, exist_ok=True)
    needed = {"xray", "xray.exe", "geoip.dat", "geosite.dat", "sing-box", "sing-box.exe", "wintun.dll"}
    copied = []
    for item in source.iterdir():
        if item.name in needed and item.is_file():
            dst = core_dir / item.name
            shutil.copy2(item, dst)
            if os.name != "nt" and item.suffix not in (".dll", ".dat"):
                dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            copied.append(item.name)
    return sorted(copied)


__all__ = [
    "platform_key", "load_manifest", "core_files_present", "cores_ready",
    "install_cores", "verify_cores", "install_from_dir",
]

if __name__ == "__main__":
    print(json.dumps(install_cores(), ensure_ascii=False, indent=2))
