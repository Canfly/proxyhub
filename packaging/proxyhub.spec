# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: onedir-сборка ProxyHub (Linux и Windows). Сборка: python -m PyInstaller packaging/proxyhub.spec
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
SEP = ";" if sys.platform == "win32" else ":"
ICON = str(ROOT / "static" / "icon.svg")
if sys.platform == "win32":
    ico = ROOT / "packaging" / "windows" / "icon.ico"
    if ico.exists():
        ICON = str(ico)

a = Analysis(
    [str(ROOT / "packaging" / "proxyhub_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "pyproject.toml"), "."),
        (str(ROOT / "static"), "static"),
        (str(ROOT / "packaging" / "versions.json"), "packaging"),
    ],
    hiddenimports=[
        "app.main", "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
        "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.websockets", "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan", "uvicorn.lifespan.on", "psutil", "zeroconf", "platformdirs",
        "app.tun_linux", "app.tun_windows",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "PyQt5", "PySide6", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="proxyhub",
    console=True,
    icon=ICON if sys.platform == "win32" else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="ProxyHub",
)
