# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build for macOS: dist/Ghost Macro Recorder.app (build_mac.sh puts it in a .dmg).
import re

version = re.search(r'^APP_VERSION = "(.*)"', open("src/app_paths.py", encoding="utf-8").read(), re.M).group(1)

a = Analysis(
    ["main.py"],
    pathex=["."],
    datas=[
        ("assets/app.ico", "assets"),
        ("assets/icon.png", "assets"),
        ("assets/icon_small.png", "assets"),
        ("assets/icon_ui.png", "assets"),
    ],
    excludes=["pytest", "_pytest", "numpy", "tkinter", "pynput"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="GhostMacroRecorder", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="GhostMacroRecorder")
app = BUNDLE(
    coll,
    name="Ghost Macro Recorder.app",
    icon="assets/icon_1024.png",
    bundle_identifier="GhostMacroRecorder.Desktop",
    version=version,
    info_plist={
        "CFBundleDisplayName": "Ghost Macro Recorder",
        "LSMinimumSystemVersion": "12.0",
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSHighResolutionCapable": True,
    },
)
