"""The engine behind the window: settings, steps, edits, files, shortcuts and what it reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from src import engine as module
from src.models import AppSettings, Macro, MacroEvent, WindowTarget

CTRL = 0xA2
TARGET = WindowTarget(hwnd=555, title="T", process_name="t.exe")


class Ghost(module.Engine):
    """An engine that remembers what it told the window."""

    def __init__(self) -> None:
        self.told: list[tuple] = []
        super().__init__(lambda event, data: self.told.append((event, data)))

    def ask(self, cmd: str, **args):
        self.request({"id": 1, "cmd": cmd, "args": args})
        reply = self.told[-1][1]
        assert "error" not in reply, reply["error"]
        return reply["result"]

    def last(self, event: str):
        return next((data for name, data in reversed(self.told) if name == event), None)

    def load(self, events) -> None:
        self._load(Macro(events=list(events)), None, dirty=True)
        self.flush()


@pytest.fixture
def ghost(monkeypatch, tmp_path):
    monkeypatch.setattr(module, "SETTINGS_PATH", tmp_path / "config.json")
    monkeypatch.setattr(module, "MACROS_DIR", tmp_path / "macros")
    monkeypatch.setattr(module.GlobalHotkeyManager, "start", lambda self: None)
    monkeypatch.setattr(module.autostart, "is_enabled", lambda: False)
    return Ghost()


def key(t: float, down: bool, vk: int) -> MacroEvent:
    return MacroEvent(timestamp=t, event_type="key_down" if down else "key_up", target=TARGET, vk_code=vk)


def mouse(t: float, what: str, x: int) -> MacroEvent:
    return MacroEvent(timestamp=t, event_type=f"mouse_{what}", target=TARGET, button="left", rel_x=x, rel_y=5)


CLICKS = [mouse(0, "down", 10), mouse(.1, "up", 10), mouse(1, "move", 30), mouse(2, "down", 50), mouse(2.1, "up", 50)]


# --- settings --------------------------------------------------------------
@pytest.mark.parametrize("asked, kept", [(1.35, 1.35), (1.37, 1.35), (0, .25), (99, 5.0), ("fast", 1.0)])
def test_speed_goes_in_steps_of_five_hundredths(ghost, asked, kept) -> None:
    ghost.ask("set", speed=asked)
    assert ghost.last("state")["settings"]["speed"] == kept
    assert AppSettings.load(module.SETTINGS_PATH).speed == kept  # survives a restart


@pytest.mark.parametrize("text, seconds", [("90", 90), ("90s", 90), ("5m", 300), ("1h", 3600), ("1:30", 90), ("soon", 60)])
def test_run_time_can_be_typed(ghost, text, seconds) -> None:
    ghost.ask("set", run_duration=text)
    assert ghost.settings.run_duration == seconds


def test_the_window_cannot_change_private_settings(ghost) -> None:
    ghost.ask("set", skipped_version="9", hotkey_play="A", nonsense=1)
    assert ghost.settings == AppSettings()
    assert "skipped_version" not in ghost.last("state")["settings"]
    ghost.request({"id": 2, "cmd": "shut_down"})
    assert "Unknown request" in ghost.told[-1][1]["error"] and not ghost.closing


@pytest.mark.parametrize("code, mods, result", [
    ("F8", [], "F8"), ("KeyR", ["CTRL", "ALT"], "CTRL+ALT+R"), ("Digit1", ["ALT"], "ALT+1"),
    ("KeyR", [], None), ("Space", ["SHIFT"], None), ("F10", [], None), ("Tab", ["CTRL"], None)])
def test_choosing_a_shortcut(ghost, code, mods, result) -> None:
    ghost.settings = AppSettings(hotkey_play="F10", hotkey_record="F9")
    ghost.ask("capture", action="record")
    answer = ghost.ask("capture", action="record", code=code, mods=mods)
    assert ghost.settings.hotkey_record == (result or "F9")
    assert ("problem" in answer) is (result is None)


def test_a_test_build_never_offers_an_older_release(ghost, monkeypatch) -> None:
    monkeypatch.setattr(module.updater, "check_latest", lambda: pytest.fail("asked GitHub"))
    monkeypatch.setattr(module, "TEST_BUILD", True)
    ghost._auto_update_check()
    ghost.ask("check_updates")
    assert "test build" in ghost.last("state")["status"] and ghost.last("state")["update"] is None


@pytest.mark.parametrize("free, says", [((), "second Ghost"), (("play", "stop", "target"), "uses F9."), (("stop", "target"), "F9 and F10")])
def test_taken_shortcuts_are_named(ghost, free, says) -> None:
    ghost.settings = AppSettings(hotkey_record="F9", hotkey_play="F10")
    ghost.hotkeys.last_results = {action: action in free for action in module.HOTKEYS}
    ghost._on_hotkeys()
    assert says in ghost.status[0]


# --- steps -----------------------------------------------------------------
def test_combos_count_and_delete_as_steps(ghost) -> None:
    ghost.ask("set", repeat_count=2, loop_delay=0)
    ghost.load([key(0, True, CTRL), key(.1, True, 0x43), key(.2, False, 0x43), key(.3, True, 0x56),
                key(.4, False, 0x56), key(.5, False, CTRL), key(1, True, 0x41), key(1.1, False, 0x41)])
    assert [r[4] for r in ghost.last("steps")["rows"]] == ["Ctrl + C", "Ctrl + V", "A"]
    state = ghost.last("state")
    assert (state["steps"], state["runs"], state["estimate"]) == (3, "2 times", "about 0:02")

    ghost._on_progress(1, 2, 5, 8)
    ghost.run_pending()
    assert ghost.last("progress")["row"] == 1

    ghost.ask("delete", rows=[0])
    assert [e.vk_code for e in ghost.macro.events] == [CTRL, 0x56, 0x56, CTRL, 0x41, 0x41]
    ghost.ask("delete", rows=[0, 77])
    assert [e.vk_code for e in ghost.macro.events] == [0x41, 0x41]


def test_live_steps_match_the_finished_list(ghost, monkeypatch) -> None:
    monkeypatch.setattr(module.MacroRecorder, "is_recording", property(lambda self: True))
    shown: list = []
    for ev in CLICKS + [key(3, True, CTRL), key(3.1, True, 0x43), key(3.2, False, 0x43), key(3.3, False, CTRL)]:
        ghost._on_event(ev)
        ghost.flush()
        update = ghost.last("steps")
        shown[update["from"]:] = update["rows"]
    finished = module.StepList()
    finished.set_events(ghost.steps.events)
    assert shown == finished.rows and len(shown) == 4


def test_every_edit_can_be_undone(ghost) -> None:
    ghost.load(CLICKS)
    ghost.ask("undo")  # nothing to undo yet
    assert ghost.macro.events == CLICKS and not ghost.last("state")["undo"]
    assert ghost.ask("step", row=2) == {"wait": 1.0, "held": 0.1, "x": 50, "y": 5, "button": "left"}
    ghost.ask("edit", row=2, wait=1.0, x=50, y=5)
    assert not ghost.last("state")["undo"]  # nothing was changed
    ghost.ask("edit", row=2, wait=3.0, x=80, y=5)
    edited = list(ghost.macro.events)
    assert [(e.timestamp, e.rel_x) for e in edited[3:]] == [(4, 80), (pytest.approx(4.1), 80)]
    ghost.ask("trim")
    ghost.ask("delete", rows=[0])
    assert len(ghost.steps.rows) == 1
    ghost.ask("undo")
    ghost.ask("undo")
    assert ghost.macro.events == edited
    ghost.ask("undo")
    assert ghost.macro.events == CLICKS
    ghost.ask("redo")
    assert ghost.macro.events == edited
    ghost.ask("trim")
    assert not ghost.last("state")["redo"]  # a new edit replaces what was undone


def labels(ghost) -> list[str]:
    return [r[4] for r in ghost.steps.rows]


SHORTCUTS = [key(0, True, CTRL), key(.1, True, 0x43), key(.2, False, 0x43), key(.3, True, 0x56),
             key(.4, False, 0x56), key(.5, False, CTRL), key(1, True, 0x41), key(1.1, False, 0x41)]  # Ctrl + C, V; A


def test_keys_of_a_step_can_be_changed(ghost) -> None:
    ghost.load(SHORTCUTS)
    assert ghost.ask("step", row=2) == {"wait": .5, "held": .1, "vk": 0x41, "modifiers": [], "key": "A"}
    ghost.ask("edit", row=2, vk=0x74)
    assert labels(ghost) == ["Ctrl + C", "Ctrl + V", "F5"]
    ghost.ask("edit", row=2, vk=0x5A, modifiers=["Shift"])
    assert labels(ghost)[2] == "Shift + Z"
    assert [e.char for e in ghost.macro.events if e.vk_code == 0x5A] == ["Z", "Z"]
    ghost.ask("edit", row=2, modifiers=["Shift", "Ctrl"])
    assert labels(ghost) == ["Ctrl + C", "Ctrl + V", "Ctrl + Shift + Z"]
    ghost.ask("edit", row=2, modifiers=[])
    assert labels(ghost)[2] == "Z" and len(ghost.macro.events) == 8  # no leftover modifiers
    ghost.ask("edit", row=2, vk=0xA0)
    assert labels(ghost)[2] == "Shift"
    ghost.ask("edit", row=2, vk=0x07)  # not a key
    assert labels(ghost)[2] == "Shift"


def test_changing_a_shared_combo_leaves_the_other_step_alone(ghost) -> None:
    ghost.load(SHORTCUTS)
    ghost.ask("edit", row=1, vk=0x42, modifiers=[])
    assert [x for x in labels(ghost) if x != "Ctrl"] == ["Ctrl + C", "B", "A"]
    held = set()
    for ev in ghost.macro.events:
        if ev.vk_code == 0x42 and ev.event_type == "key_down":
            assert CTRL not in held
        (held.add if ev.event_type == "key_down" else held.discard)(ev.vk_code)
    assert not held  # nothing stays pressed
    assert [e.timestamp for e in ghost.macro.events] == sorted(e.timestamp for e in ghost.macro.events)


def test_clicks_drags_and_scrolls_can_be_changed(ghost) -> None:
    drag = [mouse(0, "down", 10), mouse(.5, "move", 50), mouse(1, "up", 90)]
    scroll = MacroEvent(timestamp=2, event_type="mouse_scroll", target=TARGET, rel_x=5, rel_y=5, scroll_dy=-3)
    ghost.load([*drag, scroll])
    ghost.ask("edit", row=0, button="right", held=2, to_x=190, x=20)
    down, move, up, after = ghost.macro.events
    assert (down.rel_x, up.rel_x, down.button, up.button) == (20, 190, "right", "right")
    assert down.rel_x < move.rel_x < up.rel_x
    assert (move.timestamp, up.timestamp, after.timestamp) == (1, 2, 3)  # the pause after it stays 1 s
    ghost.ask("edit", row=2, scroll=5)
    assert ghost.steps.rows[-1][3] == "Scroll Up" and ghost.macro.events[-1].scroll_dy == 5
    ghost.ask("undo")
    ghost.ask("undo")
    assert ghost.macro.events == [*drag, scroll]


def test_undoing_back_to_the_saved_macro_leaves_nothing_to_save(ghost, tmp_path) -> None:
    ghost.load(CLICKS)
    ghost.ask("save", path=str(tmp_path / "a.json"))
    ghost.ask("delete", rows=[0])
    assert ghost.dirty
    ghost.ask("undo")
    assert not ghost.dirty
    ghost.ask("redo")
    assert ghost.dirty
    ghost.ask("save")
    assert not ghost.dirty
    ghost.ask("undo")
    assert ghost.dirty  # the file has the shorter macro now


def test_copied_steps_go_in_between(ghost) -> None:
    ghost.load(SHORTCUTS)
    assert ghost.ask("paste") == {}
    ghost.ask("copy", rows=[1])  # V: its Ctrl went down for C
    assert ghost.last("state")["clip"] == 1
    assert ghost.ask("paste", row=2) == {"rows": [3]}
    assert labels(ghost) == ["Ctrl + C", "Ctrl + V", "A", "Ctrl + V"]
    ghost.ask("undo")

    ghost.ask("copy", rows=[2])
    assert ghost.ask("paste", row=0) == {"rows": [2]}  # not while Ctrl is down: that would make it Ctrl + A
    assert labels(ghost) == ["Ctrl + C", "Ctrl + V", "A", "A"]
    assert [round(e.timestamp, 3) for e in ghost.macro.events[6:]] == [1, 1.1, 1.6, 1.7]  # same pauses, later
    assert ghost.ask("paste", row=0, above=True) == {"rows": [0]}
    assert labels(ghost)[:2] == ["A", "Ctrl + C"] and ghost.macro.events[0].timestamp == 0

    ghost.ask("new", force=True)
    ghost.ask("paste")  # into another macro
    assert labels(ghost) == ["A"]


def test_copying_steps_that_are_apart_keeps_their_own_pauses(ghost) -> None:
    ghost.load(CLICKS)
    ghost.ask("copy", rows=[0, 2])
    ghost.ask("paste", row=2)
    assert [round(e.timestamp, 3) for e in ghost.macro.events[5:]] == [2.3, 2.4, 3.4, 3.5]
    assert [e.rel_x for e in ghost.macro.events[5:]] == [10, 10, 50, 50]


# --- files -----------------------------------------------------------------
def test_saving_and_opening(ghost) -> None:
    assert ghost.ask("save") == {}  # nothing recorded
    ghost.load(CLICKS)
    assert ghost.ask("save") == {"ask": True}
    path = module.MACROS_DIR / "One.json"
    assert ghost.ask("save", path=str(path)) == {"saved": True}
    ghost.ask("trim")
    assert ghost.last("state")["dirty"]
    assert ghost.ask("save") == {"saved": True}  # into the same file, without asking
    assert [m["name"] for m in ghost.last("library")] == ["One"]

    ghost.ask("new")
    assert ghost.last("state")["name"] == "Untitled macro" and not ghost.steps.rows
    ghost.ask("open", path=str(path))
    state = ghost.last("state")
    assert (state["name"], state["steps"], state["dirty"], state["undo"]) == ("One", 2, False, False)

    path.write_text("broken", encoding="utf-8")
    ghost.ask("new")
    ghost.ask("open", path=str(path))
    assert ghost.last("problem")["title"] == "Couldn't open the macro"


@pytest.mark.parametrize("cmd, args", [("new", {}), ("open", {"path": "x.json"}), ("record", {}), ("quit", {})])
def test_unsaved_work_is_never_lost_without_asking(ghost, monkeypatch, cmd, args) -> None:
    monkeypatch.setattr(ghost.recorder, "start", lambda **_k: pytest.fail("recorded over unsaved work"))
    monkeypatch.setattr(ghost, "_mac_allows", lambda _what: True)
    ghost.load(CLICKS)
    ghost.ask(cmd, **args)
    asked = ghost.last("confirm")
    assert (asked["cmd"], asked["args"]) == (cmd, args)
    assert ghost.macro.events == CLICKS and not ghost.closing and ghost.last("bye") is None


# --- playing ---------------------------------------------------------------
def test_countdown_can_be_cancelled(ghost, monkeypatch) -> None:
    started = []
    monkeypatch.setattr(ghost, "_mac_allows", lambda _what: True)
    monkeypatch.setattr(ghost.player, "start", lambda **_k: started.append(1) or True)
    ghost.load(CLICKS)
    ghost.ask("set", start_delay=3)
    now = [100.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    ghost.ask("play")
    now[0] += 1.01
    ghost.run_pending()
    assert ghost.last("state")["countdown"] == 2
    ghost.ask("play")
    now[0] += 9
    ghost.run_pending()
    assert not started and ghost.last("state")["countdown"] == 0
    ghost.ask("play")
    for _ in range(3):
        now[0] += 1.01
        ghost.run_pending()
    assert started == [1]


def test_one_failed_action_does_not_stop_the_engine(ghost, monkeypatch) -> None:
    monkeypatch.setattr(sys, "excepthook", lambda *_a: None)
    ghost.post(lambda: 1 / 0)
    ghost.post(lambda: ghost.say("still here"))
    ghost.run_pending()
    assert ghost.last("state")["status"] == "still here"


# --- the real program -------------------------------------------------------
def test_the_engine_talks_over_its_pipes_and_ends_with_the_window(tmp_path) -> None:
    folder = tmp_path / "GhostMacroRecorder"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"check_updates": False, "hotkey_record": "CTRL+ALT+F21",
        "hotkey_play": "CTRL+ALT+F22", "hotkey_stop": "CTRL+ALT+F23", "hotkey_target": "CTRL+ALT+F24"}))
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "APPDATA": str(tmp_path)}
    program = subprocess.Popen([sys.executable, str(root / "main.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=env, cwd=tmp_path)
    try:
        program.stdin.write(b'nonsense\n{"id": 7, "cmd": "hello", "args": {}}\n')
        program.stdin.flush()
        seen = []
        while not seen or seen[-1].get("id") != 7:
            seen.append(json.loads(program.stdout.readline()))
        assert {"steps", "state"} <= {m.get("event") for m in seen}
        assert seen[-1]["result"]["library"] == []
        program.stdin.close()  # the window is gone
        assert program.wait(timeout=10) == 0
    finally:
        program.kill()
