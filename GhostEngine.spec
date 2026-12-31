# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build of Ghost's engine, the part without a window, for Windows and macOS.
# Makes dist/engine/, which app/pack.mjs puts inside the app.
import sys

windows = sys.platform == "win32"

a = Analysis(
    ["main.py"],
    pathex=["."],
    hiddenimports=["pynput.keyboard._win32", "pynput.mouse._win32"] if windows else [],
    excludes=["pytest", "_pytest", "numpy", "tkinter", "PIL", "PySide6", "shiboken6"] + ([] if windows else ["pynput"]),
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GhostEngine",
    console=False,
    upx=False,
    icon=["assets/app.ico"] if windows else None,
    version="version_info.txt" if windows else None,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="engine")
