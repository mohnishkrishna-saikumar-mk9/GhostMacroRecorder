"""Key combos: recorded with their modifiers, shown as one step, and held correctly on playback."""

from __future__ import annotations

import time
from unittest.mock import MagicMock

from pynput import keyboard, mouse
import pytest

from src.models import IS_MAC, AppSettings, Macro, MacroEvent, WindowTarget
from src.player import MacroPlayer
from src.recorder import MacroRecorder
from src.steps import group_steps, remove_steps

CTRL, SHIFT, ALT = 0xA2, 0xA0, 0xA4
TARGET = WindowTarget(hwnd=555, title="T", process_name="t.exe", client_width=200, client_height=100)


def ev(t: float, kind: str, vk: int = 0, name: str = "", mods: tuple[int, ...] = ()) -> MacroEvent:
    event_type = {"down": "key_down", "up": "key_up"}.get(kind, kind)
    return MacroEvent(timestamp=t, event_type=event_type, target=TARGET, vk_code=vk, key_name=name,
                      button="left" if "mouse" in kind else "", modifiers=list(mods))


def labels(events) -> list[str]:
    return [s.combo or events[s.indices[0]].event_type for s in group_steps(events)]


def copy_events() -> list[MacroEvent]:
    return [ev(0, "down", CTRL, "ctrl_l"), ev(.1, "down", 0x43, "C", (CTRL,)),
            ev(.2, "up", 0x43, "C"), ev(.3, "up", CTRL, "ctrl_l")]


# --- steps list -----------------------------------------------------------
def test_combo_is_one_step() -> None:
    steps = group_steps(copy_events())
    assert [(s.combo, s.indices) for s in steps] == [("Ctrl + C", [0, 1, 2, 3])]


def test_combo_when_modifier_is_released_first_and_keys_repeat() -> None:
    events = [ev(0, "down", SHIFT), ev(.03, "down", SHIFT), ev(.1, "down", 0x31, "!"), ev(.13, "down", 0x31, "!"),
              ev(.2, "up", SHIFT), ev(.25, "up", 0x31, "1")]
    assert labels(events) == ["Shift + 1"]


def test_two_keys_in_one_hold_and_several_modifiers() -> None:
    events = [ev(0, "down", CTRL), ev(.1, "down", 0x43), ev(.2, "up", 0x43), ev(.3, "down", SHIFT),
              ev(.4, "down", 0x56), ev(.5, "up", 0x56), ev(.6, "up", SHIFT), ev(.7, "up", CTRL)]
    assert labels(events) == ["Ctrl + C", "Ctrl + Shift + V"]


def test_sprint_added_to_a_held_key_is_a_combo_but_typing_overlap_is_not() -> None:
    sprint = [ev(0, "down", 0x57), ev(1, "down", SHIFT), ev(3, "up", SHIFT), ev(4, "up", 0x57)]
    assert labels(sprint) == ["Shift + W"]
    typing = [ev(0, "down", 0x41), ev(.05, "down", SHIFT), ev(.08, "up", 0x41),
              ev(.1, "down", 0x42), ev(.15, "up", 0x42), ev(.2, "up", SHIFT)]
    assert labels(typing) == ["A", "Shift + B"]


def test_modifier_alone_and_plain_keys() -> None:
    assert labels([ev(0, "down", ALT), ev(.1, "up", ALT)]) == ["Option" if IS_MAC else "Alt"]
    assert labels([ev(0, "down", 0x41), ev(.1, "up", 0x41)]) == ["A"]


def test_every_event_is_in_exactly_one_step() -> None:
    events = copy_events() + [ev(1, "mouse_down"), ev(1.1, "mouse_up"), ev(1.2, "up", SHIFT), ev(1.3, "down", CTRL)]
    assert sorted(i for s in group_steps(events) for i in s.indices) == list(range(len(events)))


def test_delete_keeps_a_modifier_only_while_it_is_needed() -> None:
    events = [ev(0, "down", CTRL), ev(.1, "down", 0x43), ev(.2, "up", 0x43),
              ev(.3, "down", 0x56), ev(.4, "up", 0x56), ev(.5, "up", CTRL)]
    steps = group_steps(events)
    left = remove_steps(events, steps[:1])
    assert labels(left) == ["Ctrl + V"]
    assert [e.vk_code for e in left] == [CTRL, 0x56, 0x56, CTRL]
    assert remove_steps(events, steps) == []

    click = [ev(0, "down", CTRL), ev(.1, "down", 0x43), ev(.2, "up", 0x43), ev(.3, "mouse_down"),
             ev(.4, "mouse_up"), ev(.5, "up", CTRL)]
    assert labels(remove_steps(click, group_steps(click)[:1])) == ["Ctrl", "mouse_down"]  # the click is one step


def button_ev(t: float, what: str, x: int = 0, button: str = "left", target: WindowTarget = TARGET) -> MacroEvent:
    return MacroEvent(timestamp=t, event_type=f"mouse_{what}", target=target, button=button, rel_x=x, rel_y=5)


def test_a_click_is_one_step() -> None:
    from src.gui.widgets import StepsModel

    other = WindowTarget(hwnd=TARGET.hwnd + 1, title="Other", process_name="o.exe")
    events = [button_ev(0, "down", 10), button_ev(.1, "up", 11),  # a click
              button_ev(1, "down", 10), button_ev(1.2, "move", 40), button_ev(1.7, "up", 90),  # a drag
              button_ev(2, "down", 10), button_ev(2.1, "down", 10, "right"), button_ev(2.2, "up", 10),
              button_ev(2.3, "up", 10, "right"),
              button_ev(3, "down", 10), button_ev(3.1, "up", 10, target=other),  # ends in another window
              button_ev(4, "up", 10), button_ev(5, "down", 10)]  # halves without a partner
    live, final = StepsModel(), StepsModel()
    for e in events:
        live.append(e)
    final.set_events(events)
    assert live._rows == final._rows
    assert [(r[2], r[4]) for r in final._rows] == [
        ("Left Click", "Client (10, 5)"), ("Left Drag", "Client (10, 5) to (90, 5)  ·  held 0.7s"),
        ("Mouse Move", "Client (40, 5)"), ("Left Click", "Client (10, 5)"), ("Right Click", "Client (10, 5)"),
        ("Left Down", "Client (10, 5)"), ("Left Up", "Client (10, 5)"), ("Left Up", "Client (10, 5)"),
        ("Left Down", "Client (10, 5)")]
    assert remove_steps(events, final.steps[:1]) == events[2:]  # deleting it removes the press and the release


def test_editing_a_step_keeps_everything_else() -> None:
    from src.steps import edit_step, wait_before

    sized = WindowTarget(hwnd=9, title="S", process_name="s.exe", client_width=200, client_height=100)
    events = [button_ev(0, "down", 10, target=sized), button_ev(.1, "up", 10, target=sized),
              button_ev(1, "down", 20, target=sized), button_ev(1.2, "move", 30, target=sized),
              button_ev(1.5, "up", 60, target=sized), ev(2, "down", 0x41), ev(2.1, "up", 0x41)]
    drag = group_steps(events)[1]
    assert drag.mouse == "Drag" and wait_before(events, drag) == pytest.approx(.9)
    changed = edit_step(events, drag, wait=2.0, position=(50, 25))
    assert [round(e.timestamp, 3) for e in changed] == [0, .1, 2.1, 2.3, 2.6, 3.1, 3.2]
    assert [(e.rel_x, e.rel_y) for e in changed[2:5]] == [(50, 25), (60, 25), (90, 25)]
    assert (changed[2].norm_x, changed[2].norm_y) == (.25, .25)
    assert [e.timestamp for e in events] == [0, .1, 1, 1.2, 1.5, 2, 2.1]  # the originals stay, for undo
    assert edit_step(events, group_steps(events)[0], wait=5)[0].timestamp == 0


def test_modifiers_survive_save_and_load(tmp_path) -> None:
    loaded = Macro.load(Macro(events=copy_events()).save(tmp_path / "m.json"))
    assert [e.modifiers for e in loaded.events] == [[], [CTRL], [], []]
    with pytest.raises(ValueError):
        MacroEvent.from_dict({"event_type": "key_down", "modifiers": "ctrl"})
    assert MacroEvent.from_dict({"event_type": "key_down", "modifiers": [CTRL, CTRL, 0x41]}).modifiers == [CTRL]


# --- recorder -------------------------------------------------------------
@pytest.fixture
def rec(monkeypatch):
    front = {"hwnd": 555}
    for name, fn in {
        "get_foreground_root_window": lambda: front["hwnd"],
        "get_root_window_at_point": lambda x, y: front["hwnd"],
        "get_window_target": lambda h: WindowTarget(hwnd=h, process_name=f"{h}.exe", pid=h),
        "is_sensitive_window": lambda h, p="": False,
        "is_window_matching_target": lambda h, t: h == t.hwnd,
        "screen_to_client": lambda h, x, y: (x, y),
        "get_client_size": lambda h: (200, 100),
        "held_modifier_combo": lambda base: base,
    }.items():
        monkeypatch.setattr(f"src.recorder.{name}", fn)
    r = MacroRecorder(own_pid=1)
    r._recording, r._targets, r._last_key_at = True, [TARGET], time.perf_counter()
    r.front = front
    return r


def seen(r) -> list[tuple[str, int]]:
    return [(e.event_type, e.vk_code) for e in r._events]


def test_modifier_pressed_before_the_target_was_in_front_is_not_missed(rec) -> None:
    rec.front["hwnd"] = 777
    rec._handle_key_press(keyboard.Key.ctrl_l)
    rec.front["hwnd"] = 555
    rec._handle_key_press(keyboard.KeyCode(vk=0x43, char="\x03"))
    assert seen(rec) == [("key_down", 0x43)]
    assert rec._events[0].modifiers == [CTRL]
    assert labels(rec._events) == ["Ctrl + C"]


def test_release_is_recorded_after_switching_windows(rec) -> None:
    rec._handle_key_press(keyboard.Key.alt_l)
    rec._handle_click(10, 10, mouse.Button.left, True)
    rec.front["hwnd"] = 777
    rec._handle_click(500, 10, mouse.Button.left, False)
    rec._handle_key_release(keyboard.Key.alt_l)
    rec._handle_key_press(keyboard.KeyCode.from_vk(0x41))  # typed in the other window: not ours
    rec._handle_key_release(keyboard.KeyCode.from_vk(0x41))
    assert [t for t, _vk in seen(rec)] == ["key_down", "mouse_down", "mouse_up", "key_up"]


def test_own_combo_hotkey_is_not_recorded(rec) -> None:
    rec._ignored_hotkeys = {"CTRL+ALT+T"}
    for key in (keyboard.Key.ctrl_l, keyboard.Key.alt_l, keyboard.KeyCode.from_vk(0x54)):
        rec._handle_key_press(key)
    assert rec.stop() == []


# --- playback -------------------------------------------------------------
def play(events, stop_after: float = 5.0, **overrides) -> list[tuple]:
    backend = MagicMock()
    player = MacroPlayer(backend=backend, resolve_hwnd_fn=lambda _t: 555, get_client_size_fn=lambda _h: (200, 100),
                         client_to_screen_fn=lambda _h, x, y: (x, y))
    settings = AppSettings(**{"loop_delay": 0.0, "playback_mode": "foreground", **overrides})
    assert player.start(Macro(events=events), settings)
    end = time.monotonic() + stop_after
    while player.is_playing and time.monotonic() < end:
        time.sleep(0.005)
    player.stop()
    assert not player.is_playing
    out = []
    for name, _args, kw in backend.method_calls:
        if name.endswith("_key"):
            out.append((kw["vk_code"], kw["down"], kw.get("ctrl_held")))
        elif name == "send_foreground_mouse_button":
            out.append(("mouse", kw["down"], None))
    return out


def test_normal_combo_is_played_exactly_as_recorded() -> None:
    assert [c[:2] for c in play(copy_events())] == [(CTRL, True), (0x43, True), (0x43, False), (CTRL, False)]


@pytest.mark.parametrize("mode", ["foreground", "background"])
def test_missing_modifier_is_held_around_its_key(mode) -> None:
    sent = play([ev(0, "down", 0x43, "C", (CTRL,)), ev(.02, "up", 0x43, "C")], playback_mode=mode)
    assert [c[:2] for c in sent] == [(CTRL, True), (0x43, True), (0x43, False), (CTRL, False)]
    if mode == "background":
        assert sent[1][2] is True


def test_added_modifier_stays_until_the_last_key_that_needs_it() -> None:
    sent = play([ev(0, "down", 0x57, mods=(SHIFT,)), ev(.01, "down", 0x20, mods=(SHIFT,)),
                 ev(.02, "up", 0x57), ev(.03, "up", 0x20)])
    assert [c[:2] for c in sent] == [(SHIFT, True), (0x57, True), (0x20, True), (0x57, False),
                                     (0x20, False), (SHIFT, False)]


def test_game_keys_overlap_without_being_released_early() -> None:
    events = [ev(0, "down", SHIFT), ev(.01, "down", 0x57), ev(.02, "down", 0x20), ev(.03, "up", 0x20),
              ev(.04, "down", 0x44), ev(.05, "up", 0x44), ev(.06, "up", 0x57), ev(.07, "up", SHIFT)]
    assert [c[:2] for c in play(events)] == [(e.vk_code, e.event_type == "key_down") for e in events]


def test_stop_releases_everything_that_is_held() -> None:
    events = [ev(0, "down", CTRL), ev(0, "down", 0x57), ev(0, "mouse_down"), ev(9, "mouse_up"),
              ev(9, "up", 0x57), ev(9, "up", CTRL)]
    sent = [c[:2] for c in play(events, stop_after=0.2)]
    assert sent == [(CTRL, True), (0x57, True), ("mouse", True), ("mouse", False), (0x57, False), (CTRL, False)]


def test_each_loop_starts_with_nothing_held() -> None:
    sent = [c[:2] for c in play([ev(0, "down", 0x57)], repeat_count=2)]
    assert sent == [(0x57, True), (0x57, False)] * 2


# --- live list ------------------------------------------------------------
def test_live_list_matches_the_final_list() -> None:
    from src.gui.widgets import StepsModel

    events = copy_events() + [ev(1, "down", 0x57), ev(1.1, "down", SHIFT), ev(1.2, "mouse_down"),
                              ev(1.3, "mouse_up"), ev(2, "up", SHIFT), ev(2.1, "up", 0x57), ev(3, "mouse_down")]
    live, final = StepsModel(), StepsModel()
    counts = []
    for e in events:
        live.append(e)
        counts.append(live.rowCount())
    final.set_events(events)
    assert live._rows == final._rows
    assert counts[:4] == [1, 1, 1, 1]  # Ctrl + C stays one row from the first key to the last
    assert final._rows[0][2] == "Key Combo" and final._rows[0][4].startswith("Ctrl + C")
    assert [final.step_number(i) for i in range(5)] == [1, 1, 1, 1, 2]
