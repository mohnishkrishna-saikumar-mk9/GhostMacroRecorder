"""The few things Qt can't do itself: title bar colour, always on top, sounds, opening folders."""

from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtGui import QGuiApplication

IS_MAC = sys.platform == "darwin"

if IS_MAC:
    import AppKit
    import objc

    def _window(widget):
        """The NSWindow of a Qt window; None when Qt draws elsewhere (tests)."""
        if QGuiApplication.platformName() != "cocoa":
            return None
        view = objc.objc_object(c_void_p=int(widget.winId()))
        return view.window()

    def dark_title_bar(widget, dark: bool) -> None:
        window = _window(widget)
        if window is not None:
            name = "NSAppearanceNameDarkAqua" if dark else "NSAppearanceNameAqua"
            window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(name))

    def set_on_top(widget, on: bool) -> None:
        window = _window(widget)
        if window is not None:
            window.setLevel_(AppKit.NSFloatingWindowLevel if on else AppKit.NSNormalWindowLevel)

    def is_elsewhere(widget) -> bool:
        """True if the window is on a desktop (Space) that isn't in view. A minimized one opens on this one."""
        window = _window(widget)
        return window is not None and not window.isMiniaturized() and not window.isOnActiveSpace()

    def show_quietly(widget) -> None:
        """It is still open on its own Space: nothing to bring back."""

    def bring_forward(widget) -> None:
        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

    def beep() -> None:
        sound = AppKit.NSSound.soundNamed_("Glass")
        if sound is not None:
            sound.play()

    def open_path(path) -> None:
        subprocess.Popen(["open", str(path)])

    _activity = None

    def stay_awake() -> None:
        """Keep macOS from slowing Ghost down (App Nap) while its window is hidden and a macro plays."""
        global _activity
        user_initiated, latency_critical = 0x00EFFFFF, 0xFF00000000  # the Mac itself may still go to sleep
        _activity = AppKit.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            user_initiated | latency_critical, "Playing and recording macros on time")
else:
    import ctypes
    import winsound

    from src.backend import is_on_other_desktop

    user32 = ctypes.windll.user32

    def dark_title_bar(widget, dark: bool) -> None:
        on = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(int(widget.winId()), 20, ctypes.byref(on), ctypes.sizeof(on))

    def set_on_top(widget, on: bool) -> None:
        HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
        flags = 0x0001 | 0x0002 | 0x0010  # NOSIZE | NOMOVE | NOACTIVATE
        user32.SetWindowPos(int(widget.winId()), HWND_TOPMOST if on else HWND_NOTOPMOST, 0, 0, 0, 0, flags)

    def is_elsewhere(widget) -> bool:
        """True if the window is on a desktop that isn't in view."""
        return is_on_other_desktop(int(widget.winId()))

    def show_quietly(widget) -> None:
        user32.ShowWindow(int(widget.winId()), 4)  # SW_SHOWNOACTIVATE: back from minimized, without switching to it

    def bring_forward(widget) -> None:
        user32.SetForegroundWindow(int(widget.winId()))

    def beep() -> None:
        winsound.MessageBeep(winsound.MB_ICONASTERISK)

    def open_path(path) -> None:
        os.startfile(path)  # noqa: S606

    def stay_awake() -> None:
        """Windows doesn't slow Ghost down."""
