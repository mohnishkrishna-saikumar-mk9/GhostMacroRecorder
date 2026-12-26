"""Checks against the real macOS. They need no permission, so they also run on GitHub's Macs."""

import os
import sys
import time

import pytest

if sys.platform != "darwin":
    pytest.skip("needs a Mac", allow_module_level=True)

import AppKit
import Quartz

from src import autostart, hotkeys, mac_backend, mac_hotkeys, single_instance, updater
from src.mac_keys import FLAG_COMMAND, FLAG_SHIFT, Button, Key, KeyCode


@pytest.fixture
def window():
    AppKit.NSApplication.sharedApplication()
    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((100, 100), (300, 200)), 1, 2, False)
    win.setReleasedWhenClosed_(False)
    win.setTitle_("Ghost test window")
    win.orderFrontRegardless()
    deadline = time.monotonic() + 5  # macOS lists a new window before it knows its size
    while mac_backend.get_client_size(win.windowNumber()) == (0, 0) and time.monotonic() < deadline:
        AppKit.NSRunLoop.currentRunLoop().runUntilDate_(AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.05))
    yield win
    win.close()


def test_own_window_is_measured(window) -> None:
    number = window.windowNumber()
    assert mac_backend.window_exists(number) and not mac_backend.window_exists(2_000_000_000)
    assert mac_backend.get_process_info(number)[0] == os.getpid()
    frame = window.frame()
    assert mac_backend.get_client_size(number) == (int(frame.size.width), int(frame.size.height))
    x, y = mac_backend.client_to_screen(number, 5, 7)
    assert mac_backend.screen_to_client(number, x, y) == (5, 7)
    assert mac_backend.get_root_window_at_point(x + 100, y + 100) == number
    assert isinstance(mac_backend.list_visible_windows(), list)
    mac_backend.get_foreground_root_window()
    window.orderOut_(None)
    assert mac_backend.window_exists(number)  # hidden isn't closed


@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(mac_backend.Quartz, "CGEventPost", lambda tap, e: events.append(e))
    monkeypatch.setattr(mac_backend.Quartz, "CGEventPostToPid", lambda pid, e: events.append(e))
    return events


def listen():
    seen = []
    return seen, mac_backend.InputListener(
        on_move=lambda x, y: seen.append((x, y)), on_click=lambda x, y, b, d: seen.append((x, y, b, d)),
        on_scroll=lambda x, y, dx, dy: seen.append(dy), on_press=lambda k: seen.append(("press", k)),
        on_release=lambda k: seen.append(("release", k)))


def test_what_playback_makes_is_what_the_recorder_reads(sent, window) -> None:
    backend, number = mac_backend.MacBackend(), window.windowNumber()
    x, y = mac_backend.client_to_screen(number, 10, 20)
    backend.send_background_mouse_button(number, 10, 20, "left", True)
    backend.send_background_mouse_button(number, 10, 20, "left", False)
    backend.send_foreground_mouse_scroll(50, 60, -3)
    for vk, down in ((0x5B, True), (0x43, True), (0x43, False), (0x5B, False), (0x25, True)):
        backend.send_foreground_key(vk, down=down)
    backend.send_foreground_key(0xA0, down=True)
    backend.send_foreground_key(0x41, down=True, char="A")
    assert Quartz.CGEventGetFlags(sent[-1]) & FLAG_SHIFT and not Quartz.CGEventGetFlags(sent[-1]) & FLAG_COMMAND
    seen, listener = listen()
    for event in sent:
        listener.handle(Quartz.CGEventGetType(event), event)
    assert seen[:3] == [(x, y), (x, y, Button.left, True), (x, y, Button.left, False)]
    assert seen[3:5] == [(50, 60), -3]
    keys = [(what, k if isinstance(k, Key) else k.vk) for what, k in seen[5:]]
    assert keys == [("press", Key.cmd), ("press", 0x43), ("release", 0x43), ("release", Key.cmd),
                    ("press", Key.left), ("press", Key.shift), ("press", 0x41)]
    assert seen[-1][1] == KeyCode(0x41, "A")


def test_listener_starts_or_explains_the_permission() -> None:
    _seen, listener = listen()
    try:
        listener.start()
    except RuntimeError as exc:
        assert "Input Monitoring" in str(exc)
    listener.stop()


def test_hotkeys_register_and_release() -> None:
    manager = hotkeys.GlobalHotkeyManager(lambda: None, lambda: None, lambda: None, on_set_target=lambda: None)
    manager.set_hotkeys("CTRL+ALT+F13", "CTRL+ALT+F14", "CMD+ALT+F15", "PAUSE")
    manager.start()
    assert manager.last_results == {"record": True, "play": True, "stop": True, "target": False}
    assert manager.last_suggestions["target"]
    manager.set_suspended(True)
    assert not mac_hotkeys._refs
    manager.stop()


def test_autostart_and_updates(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(autostart.Path, "home", lambda: tmp_path)
    assert not autostart.is_enabled()
    autostart.set_enabled(True)
    assert autostart.is_enabled() and b"--tray" in autostart._agent_file().read_bytes()
    autostart.set_enabled(False)
    assert not autostart.is_enabled()
    assert updater.ASSET.endswith(".dmg")


def test_second_copy_wakes_the_first(tmp_path, monkeypatch) -> None:
    import tempfile
    import threading
    from pathlib import Path

    folder = Path(tempfile.mkdtemp(dir="/tmp"))  # pytest's own path is too long for a socket
    monkeypatch.setattr(single_instance, "get_user_data_dir", lambda: folder)
    shown = threading.Event()
    assert single_instance.acquire_single_instance()
    single_instance.listen_for_show_requests(shown.set)
    assert not single_instance.acquire_single_instance()
    assert shown.wait(3)
