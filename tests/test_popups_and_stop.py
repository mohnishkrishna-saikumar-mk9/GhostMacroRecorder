"""Pop-ups get their own clicks, maximized windows stay so, Stop reaches every window, settings survive damage."""

from __future__ import annotations

import json
import time
from unittest.mock import MagicMock

import pytest

from src import win32_backend
from src.models import AppSettings, Macro, MacroEvent, WindowTarget
from src.player import MacroPlayer

MAIN = WindowTarget(hwnd=555, title="Main", process_name="game.exe", class_name="Main", pid=9,
                    client_width=200, client_height=100)
DIALOG = {"hwnd": 777, "title": "Save", "process_name": "game.exe", "class_name": "#32770", "pid": 9}


def click(t: float, target: WindowTarget) -> list[MacroEvent]:
    return [MacroEvent(timestamp=t + d, event_type=kind, target=target, button="left", rel_x=5, rel_y=6)
            for d, kind in ((0, "mouse_down"), (.01, "mouse_up"))]


def play(macro: Macro, popups, stop_after: float = 0.0, **overrides):
    """Play into MAIN with a fake backend. popups(main, loose) -> the open pop-up's handle, or 0."""
    backend, messages = MagicMock(), []
    player = MacroPlayer(
        backend=backend,
        resolve_hwnd_fn=lambda t: t.hwnd if t.hwnd == 555 else 0,
        get_client_size_fn=lambda _h: (200, 100),
        client_to_screen_fn=lambda h, x, y: (x + h, y + h),
        on_state_change=lambda _on, msg: messages.append(msg),
        find_popup_fn=lambda _t, main, loose, known: popups(main, loose),
    )
    began = time.monotonic()
    assert player.start(macro, AppSettings(**{"loop_delay": 0.0, **overrides}), override_target=MAIN)
    if stop_after:
        time.sleep(stop_after)
        player.stop()
    while player.is_playing and time.monotonic() - began < 6:
        time.sleep(0.005)
    assert not player.is_playing
    return backend, messages[-1], time.monotonic() - began


def clicks(backend) -> list[tuple[int, bool]]:
    return [(c.args[0], c.args[4]) for c in backend.send_background_mouse_button.call_args_list]


# --- pop-ups --------------------------------------------------------------
@pytest.mark.parametrize("version, marked", [(2, True), (1, False)])  # new recordings, and files saved by 1.0/1.1
def test_popup_click_goes_to_the_popup(version, marked) -> None:
    dialog = WindowTarget(**DIALOG, **({"popup": True} if marked else {}))
    macro = Macro(version=version, default_target=MAIN, events=click(0, MAIN) + click(.05, dialog))
    backend, message, _ = play(macro, lambda main, loose: 888 if main == 555 else 0)
    assert clicks(backend) == [(555, True), (555, False), (888, True), (888, False)]
    assert message == "Playback complete."


def test_second_chosen_window_is_not_mistaken_for_a_popup() -> None:
    other = WindowTarget(**DIALOG)  # same app, another kind of window, but recorded as a target of its own
    backend, _, _ = play(Macro(default_target=MAIN, events=click(0, other)), lambda main, loose: 888)
    assert clicks(backend) == [(555, True), (555, False)]


def test_waits_for_a_slow_popup() -> None:
    opens = time.monotonic() + .4
    macro = Macro(default_target=MAIN, events=click(0, WindowTarget(**DIALOG, popup=True)))
    backend, message, _ = play(macro, lambda main, loose: 888 if time.monotonic() > opens else 0)
    assert clicks(backend) == [(888, True), (888, False)]
    assert message == "Playback complete."


def test_popup_that_never_opens_is_skipped_or_stops_but_never_clicks_the_main_window() -> None:
    dialog = WindowTarget(**DIALOG, popup=True)
    macro = Macro(default_target=MAIN, events=click(0, dialog) + click(.02, dialog))
    backend, message, took = play(macro, lambda main, loose: 0)
    assert clicks(backend) == []
    assert message == "Playback complete — but a pop-up in game.exe wasn't open, so 2 actions were skipped."
    assert took < 2.5  # waits for it once, not before every click

    backend, message, _ = play(macro, lambda main, loose: 0, playback_mode="foreground")
    assert backend.method_calls == []
    assert message == "Stopped: a pop-up in game.exe didn't open."


def test_stop_does_not_wait_for_a_popup() -> None:
    macro = Macro(default_target=MAIN, events=click(0, WindowTarget(**DIALOG, popup=True)))
    backend, message, took = play(macro, lambda main, loose: 0, stop_after=.15)
    assert message == "Playback stopped."
    assert took < .8


def test_popup_that_hides_on_press_still_gets_the_button_released() -> None:
    open_now = [888]
    macro = Macro(default_target=MAIN, events=click(0, WindowTarget(**DIALOG, popup=True)))
    backend, message, _ = play(macro, lambda main, loose: open_now.pop() if open_now else 0,
                               playback_mode="foreground")
    sent = [(c.args[:2], c.kwargs["down"]) for c in backend.send_foreground_mouse_button.call_args_list]
    assert sent == [((893, 894), True), ((893, 894), False)]


def test_popup_mark_survives_save_and_load(tmp_path) -> None:
    dialog = WindowTarget(**DIALOG, popup=True)
    loaded = Macro.load(Macro(default_target=MAIN, events=click(0, MAIN) + click(1, dialog)).save(tmp_path / "m.json"))
    assert [e.target.popup for e in loaded.events] == [False, False, True, True]
    assert loaded.version == 2


@pytest.fixture
def make_window():
    """Create real, tiny windows off-screen that never take the focus."""
    user32, made = win32_backend.user32, []

    def make(title: str, owner: int = 0, visible: bool = True, style: int = 0, cls: str = "STATIC") -> int:
        hwnd = user32.CreateWindowExW(0x08000080, cls, title, 0x80000000 | (0x10000000 if visible else 0) | style,
                                      -30000, -30000, 120, 90, owner or None, None, None, None)
        assert hwnd
        made.append(int(hwnd))
        return int(hwnd)

    yield make
    for hwnd in reversed(made):
        user32.DestroyWindow(hwnd)


def test_find_popup_with_real_windows(make_window) -> None:
    find = win32_backend.find_popup
    game1, game2 = make_window("Game"), make_window("Game")
    save1, save2 = make_window("Save", game1), make_window("Save", game2)
    nested = make_window("Overwrite?", save1)
    recorded = win32_backend.get_window_target(save1)
    assert recorded.popup and win32_backend.get_window_target(nested).popup
    assert not win32_backend.get_window_target(game1).popup
    helper = make_window("", visible=False)
    assert not win32_backend.get_window_target(make_window("App", helper)).popup  # hidden helper owner

    assert find(recorded, game1) == save1
    assert find(recorded, game2) == save2  # the same macro played into the second copy
    assert find(win32_backend.get_window_target(nested), game1) == nested
    assert win32_backend.is_window_matching_target(nested, win32_backend.get_window_target(game1))

    win32_backend.user32.ShowWindow(save2, 0)
    assert find(recorded, game2) == 0  # hidden: never falls back to the main window
    renamed = make_window("Save as", game2)
    assert find(recorded, game2) == 0
    assert find(recorded, game2, loose=True) == renamed


# --- maximized windows ----------------------------------------------------
def test_activating_keeps_a_window_maximized(make_window, monkeypatch) -> None:
    user32 = win32_backend.user32
    monkeypatch.setattr(user32, "SetForegroundWindow", lambda _h: True)  # don't take the focus while testing
    shown = []
    real_show = user32.ShowWindow
    monkeypatch.setattr(user32, "ShowWindow", lambda h, how: shown.append(how) or real_show(h, how))
    hwnd = make_window("Big", style=0x01000000 | 0x00CF0000)
    assert user32.IsZoomed(hwnd)
    assert win32_backend.Win32Backend().activate_window(hwnd)
    assert user32.IsZoomed(hwnd)
    assert shown == []

    real_show(hwnd, 7)  # minimize without activating
    win32_backend.Win32Backend().activate_window(hwnd)
    assert shown == [9]
    assert user32.IsZoomed(hwnd)  # comes back maximized


# --- Stop with several windows --------------------------------------------
class FakePlayer:
    made: list["FakePlayer"] = []

    def __init__(self, on_progress=None, on_state_change=None) -> None:
        self.report, self.is_playing = on_state_change, False
        FakePlayer.made.append(self)

    def start(self, macro, settings, override_target=None) -> bool:
        self.is_playing = True
        return True

    def finish(self, message: str = "Playback complete.") -> None:
        if self.is_playing:
            self.is_playing = False
            if self.report:
                self.report(False, message)

    def request_stop(self) -> None:
        pass

    def stop(self) -> None:
        self.finish("Playback stopped.")


@pytest.fixture
def window(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.gui import window as module

    app = QApplication.instance() or QApplication([])
    FakePlayer.made = []
    monkeypatch.setattr(module, "MacroPlayer", FakePlayer)
    monkeypatch.setattr(module, "SETTINGS_PATH", tmp_path / "config.json")
    monkeypatch.setattr(module, "MACROS_DIR", tmp_path / "macros")
    monkeypatch.setattr(module.GlobalHotkeyManager, "start", lambda self: None)
    monkeypatch.setattr(module.QtTray, "start", lambda self: None)
    win = module.MainWindow(start_hidden=True)
    win.notes = []
    monkeypatch.setattr(win.tray, "notify", lambda *a: win.notes.append(a))
    win.macro.events = click(0, MAIN)
    win._targets = [MAIN, WindowTarget(hwnd=556), WindowTarget(hwnd=557)]
    yield win
    win._is_closing = True
    win.ticker.stop()
    win.deleteLater()
    app.processEvents()


def test_stop_reaches_every_window_after_the_first_has_finished(window) -> None:
    window.settings.on_finish = "notify"
    window._start_playback()
    first, second, third = FakePlayer.made
    first.finish()
    assert window.is_playing and "2 more windows" in window.lbl_status.text()

    window.toggle_play()  # Play again means Stop, not a second run that forgets the others
    assert not (second.is_playing or third.is_playing or window.is_playing)
    assert len(FakePlayer.made) == 3
    assert window.lbl_status.text() == "Playback stopped."
    assert window.notes == []

    window._start_playback()
    second, third = FakePlayer.made[3:]
    window.stop_all()
    assert not (first.is_playing or second.is_playing or third.is_playing)


def test_finish_is_reported_once_with_the_most_useful_message(window) -> None:
    window.settings.on_finish = "notify"
    window._start_playback()
    first, second, third = FakePlayer.made
    first.finish()
    second.finish("Playback complete — but game.exe wasn't open, so 1 action was skipped.")
    assert window.notes == []
    third.finish()
    assert len(window.notes) == 1 and "skipped" in window.notes[0][1]
    assert "skipped" in window.lbl_status.text()


# --- settings file --------------------------------------------------------
@pytest.mark.parametrize("damage", [b"[]", b"null", b"3", b"\xff\xfe\x00bad", b"\x00" * 40, b'{"speed": 2', b"",
                                    b"[" * 100_000])
def test_damaged_settings_file_gives_defaults(tmp_path, damage) -> None:
    path = tmp_path / "config.json"
    path.write_bytes(damage)
    assert AppSettings.load(path) == AppSettings()


def test_bad_values_fall_back_and_good_ones_are_kept(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"speed": "fast", "repeat_count": null, "run_duration": NaN, "loop_delay": -4, "hotkey_play": 7,'
                    ' "playback_mode": "sideways", "always_on_top": "yes", "humanize_pct": 1e400, "start_delay": 3,'
                    ' "hotkey_record": "F8", "record_mouse_moves": true, "unknown": 1}', encoding="utf-8")
    assert AppSettings.load(path) == AppSettings(loop_delay=0.0, start_delay=3, hotkey_record="F8",
                                                 record_mouse_moves=True)


def test_settings_round_trip_and_leave_no_temp_file(tmp_path) -> None:
    changed = AppSettings(playback_mode="foreground", speed=2.5, repeat_count=0, on_finish="sound",
                          appearance_mode="Light", hotkey_stop="CTRL+F12", last_update_check=1798190000.5)
    path = changed.save(tmp_path / "config.json")
    assert AppSettings.load(path) == changed
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]
    assert json.loads(path.read_text(encoding="utf-8"))["speed"] == 2.5
