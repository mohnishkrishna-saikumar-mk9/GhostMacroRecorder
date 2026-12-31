"""Start Ghost Macro Recorder when you sign in (per-user, no admin needed).

Windows: the standard HKCU ...\\CurrentVersion\\Run key. macOS: a LaunchAgent file in the user's
Library. The app is launched with --tray so it starts quietly with hotkeys ready.
"""

from __future__ import annotations

from pathlib import Path
import plistlib
import os
import sys

IS_MAC = sys.platform == "darwin"
if not IS_MAC:
    import winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "GhostMacroRecorder"


def launch_command() -> str:
    app = os.environ.get("GHOST_APP")  # the window, which starts this program
    if app:
        return f'"{app}" --tray'
    if getattr(sys, "frozen", False):  # installed .exe
        return f'"{sys.executable}" --tray'
    # Running from source: use pythonw.exe so no console window appears
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    return f'"{pythonw if pythonw.exists() else exe}" "{main_py}" --tray'


def _agent_file() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{VALUE_NAME}.plist"


def _set_agent(enabled: bool) -> None:
    path = _agent_file()
    if not enabled:
        path.unlink(missing_ok=True)
        return
    app = os.environ.get("GHOST_APP") or sys.executable
    command = [app, "--tray"]
    if app == sys.executable and not getattr(sys, "frozen", False):
        command.insert(1, str(Path(__file__).resolve().parent.parent / "main.py"))
    elif app.startswith("/Volumes/") or "/AppTranslocation/" in app:
        # Opened from the disk image: that place is gone after a restart
        raise OSError("move Ghost to the Applications folder first, then open it from there")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({"Label": VALUE_NAME, "ProgramArguments": command, "RunAtLoad": True,
                                     "ProcessType": "Interactive"}))


def is_enabled() -> bool:
    if IS_MAC:
        return _agent_file().exists()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return bool(value)
    except OSError:
        return False


def set_enabled(enabled: bool) -> None:
    if IS_MAC:
        _set_agent(enabled)
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass


def startup_folder() -> Path:
    """The user's Startup folder (shortcuts here run at sign-in)."""
    if IS_MAC:
        return _agent_file().parent

    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
