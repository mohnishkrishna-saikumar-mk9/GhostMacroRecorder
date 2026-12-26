"""Apps on another Windows desktop (Task View) can be chosen, found and played into."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest

from src import win32_backend
from src.models import AppSettings, Macro, MacroEvent, WindowTarget
from src.player import MacroPlayer


@pytest.fixture
def windows():
    """A real main window with a dialog, off-screen; they never take the focus."""
    user32, made = win32_backend.user32, []
    for title in ("Desktop test main", "Desktop test dialog"):
        made.append(int(user32.CreateWindowExW(0x08000080, "STATIC", title, 0x90000000, -30000, -30000, 120, 90,
                                               made[0] if made else None, None, None, None)))
    yield made
    for hwnd in reversed(made):
        user32.DestroyWindow(hwnd)


@pytest.mark.parametrize("other_desktop", [True, False])  # False: a sleeping Store app, which stays hidden
def test_windows_on_another_desktop_are_listed_and_found(windows, monkeypatch, other_desktop) -> None:
    main, dialog = windows
    recorded = win32_backend.get_window_target(dialog)
    recorded.hwnd = 0
    monkeypatch.setattr(win32_backend, "_is_window_cloaked", lambda h: h in windows)
    monkeypatch.setattr(win32_backend, "is_on_other_desktop", lambda h: other_desktop and h in windows)
    listed = {t.hwnd for t in win32_backend.list_visible_windows()}
    assert (main in listed) is other_desktop
    assert win32_backend.find_popup(recorded, main) == (dialog if other_desktop else 0)


def test_window_in_view_is_not_on_another_desktop(windows) -> None:
    assert win32_backend.is_on_other_desktop(windows[0]) is False
    assert win32_backend.is_on_other_desktop(0) is False


def test_asking_windows_about_a_hidden_window_is_safe(windows, monkeypatch) -> None:
    monkeypatch.setattr(win32_backend, "_is_window_cloaked", lambda _h: True)  # forces the real question
    for _ in range(20):
        assert win32_backend.is_on_other_desktop(windows[0]) is False


@pytest.mark.parametrize("arrives", [True, False])
def test_foreground_never_clicks_on_the_wrong_desktop(arrives) -> None:
    target = WindowTarget(hwnd=555, title="T", process_name="game.exe")
    backend, messages = MagicMock(), []
    backend.activate_window.return_value = arrives
    backend.is_on_other_desktop.return_value = not arrives
    player = MacroPlayer(backend=backend, resolve_hwnd_fn=lambda _t: 555, get_client_size_fn=lambda _h: (200, 100),
                         client_to_screen_fn=lambda _h, x, y: (x, y), on_state_change=lambda _on, m: messages.append(m))
    events = [MacroEvent(timestamp=t, event_type=k, target=target, button="left")
              for t, k in ((0, "mouse_down"), (.01, "mouse_up"))]
    assert player.start(Macro(events=events), AppSettings(playback_mode="foreground"))
    end = time.monotonic() + 5
    while player.is_playing and time.monotonic() < end:
        time.sleep(0.005)
    assert backend.send_foreground_mouse_button.call_count == (2 if arrives else 0)
    assert messages[-1].startswith("Playback complete" if arrives else "Stopped: the app is on another desktop")


@pytest.mark.parametrize("elsewhere", [True, False])
def test_ghost_does_not_pull_you_back_to_its_desktop(monkeypatch, elsewhere) -> None:
    from types import SimpleNamespace
    from src.gui import native, window as module

    calls = []
    monkeypatch.setattr(native, "is_on_other_desktop", lambda _h: elsewhere)
    monkeypatch.setattr(native, "user32", SimpleNamespace(ShowWindow=lambda h, how: calls.append(how)))
    ghost = SimpleNamespace(winId=lambda: 1, show_from_tray=lambda: calls.append("front"))
    module.MainWindow._show_after_run(ghost)
    assert calls == ([4] if elsewhere else ["front"])
