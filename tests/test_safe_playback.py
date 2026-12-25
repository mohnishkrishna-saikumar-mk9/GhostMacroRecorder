"""Big macros reopen, saved macros find the right window, and a closed target never gets stray clicks."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

import pytest

from src import models, win32_backend
from src.models import AppSettings, Macro, MacroEvent, WindowTarget
from src.player import MacroPlayer

TARGET = WindowTarget(hwnd=555, title="T", process_name="game.exe", client_width=200, client_height=100)


def ev(t: float, kind: str, **kw) -> MacroEvent:
    kw = {"button": "left", **kw} if kind in ("mouse_down", "mouse_up") else kw
    return MacroEvent(timestamp=t, event_type=kind, target=TARGET, **kw)


# --- 1. large macros ------------------------------------------------------
def test_long_mouse_recording_can_be_reopened(tmp_path) -> None:
    target = WindowTarget(123456, "Untitled - Notepad", "notepad.exe", "Notepad", 1234, 1200, 800)
    events = [MacroEvent(round(i * .025, 4), "mouse_move", target, 400, 300, .333333, .375, 700, 500)
              for i in range(40_000)]  # about 17 minutes
    path = Macro(name='Say "hi" é', default_target=target, events=events).save(tmp_path / "long.json")
    assert path.stat().st_size > 10 * 1024 * 1024  # over the old limit
    loaded = Macro.load(path)
    assert loaded.name == 'Say "hi" é'
    assert loaded.default_target == target
    assert loaded.events == events


def test_empty_macro_and_old_indented_files_still_load(tmp_path) -> None:
    assert Macro.load(Macro().save(tmp_path / "empty.json")).events == []
    old = tmp_path / "old.json"
    old.write_text('{\n  "name": "old",\n  "version": 1,\n  "default_target": null,\n  "events": [\n'
                   '    {\n      "timestamp": 1.0,\n      "event_type": "mouse_move"\n    }\n  ]\n}', encoding="utf-8")
    assert len(Macro.load(old).events) == 1


@pytest.mark.parametrize("limit, value", [("MAX_MACRO_EVENTS", 1), ("MAX_MACRO_FILE_BYTES", 100)])
def test_too_big_is_refused_on_save_and_keeps_the_old_file(tmp_path, monkeypatch, limit, value) -> None:
    path = Macro(name="good").save(tmp_path / "m.json")
    monkeypatch.setattr(models, limit, value)
    with pytest.raises(ValueError, match="Trim moves"):
        Macro(events=[ev(0, "mouse_down"), ev(1, "mouse_up")]).save(path)
    monkeypatch.undo()
    assert Macro.load(path).name == "good"
    assert [p.name for p in tmp_path.iterdir()] == ["m.json"]


# --- 2. reused window handles ---------------------------------------------
def test_reused_handle_of_another_app_is_not_used(monkeypatch) -> None:
    # A plain hidden window: a second Tk() in one test run fails now and then on Windows
    user32 = win32_backend.user32
    hwnd = user32.CreateWindowExW(0, "STATIC", "Real title", 0, 0, 0, 100, 100, None, None, None, None)
    assert hwnd
    try:
        pid, proc = win32_backend.get_process_info(hwnd)
        cls, title = win32_backend.get_class_name(hwnd), win32_backend.get_window_text(hwnd)
        real = WindowTarget(hwnd=7, title="Doc", process_name="notepad.exe", class_name="Notepad")
        monkeypatch.setattr(win32_backend, "list_visible_windows", lambda exclude_pid=None: [real])
        find = win32_backend.resolve_target_hwnd

        assert find(WindowTarget(hwnd, title, proc, cls, pid)) == hwnd
        assert find(WindowTarget(hwnd, "title changed", proc, cls, pid)) == hwnd  # same run of the app
        assert find(WindowTarget(hwnd, "Doc", "notepad.exe", "Notepad", 1)) == 7  # finds the real one
        assert find(WindowTarget(hwnd, "x", "other.exe", "X", 1)) == 0
        assert find(WindowTarget(hwnd, title, proc, "OtherClass", pid)) == 0
        assert find(WindowTarget(hwnd, "other window", proc, cls, pid + 1)) == 0  # another run, other window
    finally:
        user32.DestroyWindow(hwnd)


# --- 3. closed target -----------------------------------------------------
def play(events, open_windows, resolve=None, **overrides):
    """Play with a fake backend; `open_windows` is the live set of handles that exist."""
    backend, messages = MagicMock(), []
    player = MacroPlayer(
        backend=backend,
        resolve_hwnd_fn=resolve or (lambda t: t.hwnd if t.hwnd in open_windows else 0),
        get_client_size_fn=lambda _h: (200, 100),
        client_to_screen_fn=lambda _h, x, y: (x + 1000, y + 1000),
        window_exists_fn=lambda h: h in open_windows,
        on_state_change=lambda _on, msg: messages.append(msg),
    )
    settings = AppSettings(**{"loop_delay": 0.0, "playback_mode": "foreground", **overrides})
    assert player.start(Macro(events=events), settings)
    end = time.monotonic() + 5
    while player.is_playing and time.monotonic() < end:
        time.sleep(0.005)
    assert not player.is_playing
    return backend, messages[-1]


@pytest.mark.parametrize("event", [
    ev(0, "mouse_down", screen_x=50, screen_y=60),
    ev(0, "key_down", vk_code=0x41),
    ev(0, "mouse_scroll", scroll_dy=1),
])
def test_foreground_sends_nothing_when_target_is_closed(event) -> None:
    backend, message = play([ev(0, "mouse_move"), event], set())
    assert backend.method_calls == []
    assert message == "Stopped: game.exe isn't open. Open it and play again."


def test_foreground_stops_when_target_closes_while_playing() -> None:
    windows = {555}
    backend = play([ev(0, "mouse_down", rel_x=5, rel_y=6), ev(.05, "key_down", vk_code=0x41)], windows)[0]
    assert backend.send_foreground_key.call_count == 2  # the press, and its release at the end

    def closing(t):
        windows.discard(555)  # found once, then gone
        return 555

    backend, message = play([ev(0, "key_down", vk_code=0xA2), ev(.05, "mouse_down")], windows, resolve=lambda t: (
        closing(t) if 555 in windows else 0))
    assert message.startswith("Stopped: game.exe")
    assert backend.send_foreground_mouse_button.call_count == 0
    assert [c.kwargs["down"] for c in backend.send_foreground_key.call_args_list] == [True, False]  # Ctrl let go


def test_menu_that_closes_on_press_still_gets_its_release_in_place() -> None:
    windows = {555}
    backend, message = play([ev(0, "mouse_down", rel_x=5, rel_y=6), ev(.01, "mouse_up", rel_x=5, rel_y=6)], windows,
                            resolve=lambda t: windows.discard(555) or 555)
    calls = [(c.args, c.kwargs) for c in backend.send_foreground_mouse_button.call_args_list]
    assert calls == [((1005, 1006, "left"), {"down": True}), ((1005, 1006, "left"), {"down": False})]
    assert message == "Playback complete."


def test_background_says_what_was_skipped() -> None:
    backend, message = play([ev(0, "mouse_down"), ev(0, "mouse_up"), ev(0, "mouse_down"), ev(0, "mouse_up")], set(),
                            playback_mode="background")
    assert backend.method_calls == []
    assert message == "Playback complete — but game.exe wasn't open, so 2 actions were skipped."


def test_steps_without_any_target_still_use_screen_positions() -> None:
    click = MacroEvent(timestamp=0, event_type="mouse_down", button="left", screen_x=50, screen_y=60)
    backend, message = play([click], set())
    backend.send_foreground_mouse_button.assert_any_call(50, 60, "left", down=True)
    assert message == "Playback complete."
