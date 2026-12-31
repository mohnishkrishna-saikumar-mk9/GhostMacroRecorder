"""The part of Ghost without a window: recording, playing, shortcuts, files and updates.

The window is a separate program (app/, made with Electron). They exchange one JSON object per line:
the window sends {"id", "cmd", "args"} and gets {"id", "result"}; Ghost also sends {"event", "data"}
whenever something changes. Everything runs on one thread, in order; other threads use post().
"""

from __future__ import annotations

from dataclasses import asdict, replace
import heapq
import itertools
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any, Callable, Optional

from src import autostart, updater
from src.app_paths import APP_NAME, APP_VERSION, TEST_BUILD, get_macros_dir, get_settings_path
from src.backend import IS_MAC, get_foreground_root_window, get_window_target, is_on_other_desktop, list_visible_windows
from src.hotkeys import GlobalHotkeyManager, canonical_hotkey, display_hotkey
from src.keys import is_key, key_fields
from src.models import MAX_MACRO_EVENTS, AppSettings, Macro, MacroEvent, WindowTarget, _clean_setting
from src.player import MacroPlayer
from src.recorder import MacroRecorder
from src.steps import (Clip, StepList, copy_steps, edit_step, key_label, paste_steps, remove_steps, set_end, set_keys,
                       set_length, step_keys, step_length, wait_before)

if IS_MAC:
    from src import mac_backend

SETTINGS_PATH = get_settings_path()
MACROS_DIR = get_macros_dir()
SPEED_STEP = 0.05
MAX_LISTED = 500
MAX_UNDO = 100
HOTKEYS = {"record": ("hotkey_record", "Record / stop"), "play": ("hotkey_play", "Play / stop"),
           "stop": ("hotkey_stop", "Stop everything"), "target": ("hotkey_target", "Target current app")}
PRIVATE_SETTINGS = {"last_update_check", "skipped_version"}
COMMANDS = frozenset({
    "hello", "set", "record", "play", "stop", "new", "open", "save", "undo", "redo", "delete", "trim", "step", "edit", "key",
    "listen", "copy", "paste",
    "windows", "target", "pick", "autostart", "capture", "use_key", "check_updates", "update", "skip_update",
    "open_privacy", "quit",
})
NAMED_KEYS = {"Space": "SPACE", "PageUp": "PAGEUP", "PageDown": "PAGEDOWN", "Insert": "INSERT", "Delete": "DELETE",
              "Home": "HOME", "End": "END", "Pause": "PAUSE", "ScrollLock": "SCROLLLOCK"}


def parse_duration(text: str) -> Optional[float]:
    """Parse '90', '90s', '5m', '1h', '1:30' or '1:02:03' into seconds."""
    raw = str(text).strip().lower().replace(" ", "")
    if not raw:
        return None
    try:
        if ":" in raw:
            total = 0.0
            for part in raw.split(":"):
                total = total * 60 + float(part or 0)
            return total
        unit = {"s": 1, "m": 60, "h": 3600}.get(raw[-1])
        return float(raw[:-1]) * unit if unit else float(raw)
    except ValueError:
        return None


def fmt_duration(seconds: float) -> str:
    seconds = int(round(max(0.0, seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


class Engine:
    def __init__(self, emit: Callable[[str, Any], None], own_pid: int = 0) -> None:
        self.emit = emit
        self.own_pid = own_pid or os.getpid()
        self.own_window = 0
        self.settings = AppSettings.load(SETTINGS_PATH)
        self.macro = Macro()
        self.steps = StepList()
        self.file: Optional[Path] = None
        self.dirty = False
        self._saved: Optional[list[MacroEvent]] = None  # the events as they are in the file
        self.closing = False
        self.status = ("Ready to record", "info")
        self._undo: list[list[MacroEvent]] = []
        self._redo: list[list[MacroEvent]] = []
        self._clip: Optional[Clip] = None  # copied steps
        self._targets: list[WindowTarget] = []  # the chosen windows (several = play in all of them)
        self._choices: list[WindowTarget] = []
        self._picking = 0
        self._countdown = 0
        self._extra_players: list[MacroPlayer] = []
        self._runs_left = 0  # windows the macro is still playing in
        self._run_messages: list[str] = []
        self._play_started = 0.0
        self._progress: Optional[tuple] = None
        self._live_from: Optional[int] = None
        self._capturing = False
        self._hotkeys_seen = -1
        self._update: Optional[updater.UpdateInfo] = None
        self._update_state = ""  # "" | "available" | "downloading" | "installing"
        self._changed = True
        self._rows_changed = True

        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._timers: list[tuple[float, int, Callable[[], None]]] = []
        self._order = itertools.count()

        self.recorder = MacroRecorder(own_pid=self.own_pid,
                                      on_event=lambda ev: self.post(lambda: self._on_event(ev)),
                                      on_state_change=lambda on: self.post(lambda: self._on_record_state(on)))
        self.player = MacroPlayer(on_progress=self._on_progress,
                                  on_state_change=lambda on, msg: self.post(lambda: self._on_play_state(on, msg)))
        self.hotkeys = GlobalHotkeyManager(
            on_toggle_record=lambda: self.post(self.cmd_record), on_toggle_play=lambda: self.post(self.cmd_play),
            on_stop_all=lambda: self.post(self.cmd_stop), on_set_target=lambda: self.post(self._target_current),
            on_registered=lambda _r: self.post(self._on_hotkeys))
        self._bind_hotkeys()

    # ================================================================== the one thread everything runs on
    def post(self, job: Callable[[], None]) -> None:
        """Run a job on Ghost's own thread. Safe to call from any thread."""
        self._jobs.put(job)

    def later(self, seconds: float, job: Callable[[], None]) -> None:
        heapq.heappush(self._timers, (time.monotonic() + seconds, next(self._order), job))

    def run_pending(self, wait: float = 0.0) -> None:
        """Run what is due, waiting up to `wait` seconds for something to do."""
        if self._timers:
            wait = min(wait, max(0.0, self._timers[0][0] - time.monotonic()))
        try:
            job = self._jobs.get(timeout=wait) if wait > 0 else self._jobs.get_nowait()
            while True:
                self._run(job)
                job = self._jobs.get_nowait()
        except queue.Empty:
            pass
        while self._timers and self._timers[0][0] <= time.monotonic():
            self._run(heapq.heappop(self._timers)[2])
        self.flush()

    def _run(self, job: Callable[[], None]) -> None:
        try:
            job()
        except Exception as exc:  # one failed action must not take Ghost down
            sys.excepthook(*sys.exc_info())
            self.say(f"Something went wrong: {exc}", "warn")

    def start(self) -> None:
        self.hotkeys.start()
        self.later(6, self._auto_update_check)

    def request(self, message: dict[str, Any]) -> None:
        """Answer one request from the window."""
        cmd, args = message.get("cmd"), message.get("args") or {}
        reply: dict[str, Any] = {"id": message.get("id")}
        if cmd in COMMANDS and isinstance(args, dict):
            try:
                reply["result"] = getattr(self, f"cmd_{cmd}")(**args)
            except Exception as exc:
                sys.excepthook(*sys.exc_info())
                reply["error"] = str(exc)
        else:
            reply["error"] = f"Unknown request: {cmd}"
        self.flush()
        self.emit("", reply)

    # ================================================================== what the window sees
    def say(self, text: str, tone: str = "info") -> None:
        self.status = (text, tone)
        self._changed = True

    def flush(self) -> None:
        if self._rows_changed:
            self._rows_changed, self._live_from = False, None
            self.emit("steps", {"from": 0, "rows": self.steps.rows})
        elif self._live_from is not None:
            self.emit("steps", {"from": self._live_from, "rows": self.steps.rows[self._live_from:]})
            self._live_from = None
        if self._progress is not None:
            self.emit("progress", self._describe_progress())
        if self._changed:
            self._changed = False
            self.emit("state", self.state())

    def state(self) -> dict[str, Any]:
        s = self.settings
        runs, estimate = self._estimate()
        return {
            "version": APP_VERSION, "test_build": TEST_BUILD, "mac": IS_MAC,
            "settings": {k: v for k, v in asdict(s).items() if k not in PRIVATE_SETTINGS},
            "autostart": autostart.is_enabled(),
            "name": self.file.stem if self.file else "Untitled macro", "file": str(self.file or ""),
            "dirty": self.dirty, "steps": len(self.steps.rows), "duration": self.macro.duration,
            "clip": self._clip.steps if self._clip else 0, "undo": bool(self._undo), "redo": bool(self._redo),
            "recording": self.recorder.is_recording, "playing": self.is_playing, "countdown": self._countdown,
            "picking": self._picking, "targets": [self._describe(t) for t in self._targets],
            "status": self.status[0], "tone": self.status[1], "runs": runs, "estimate": estimate,
            "keys": {action: {"key": getattr(s, attr), "label": display_hotkey(getattr(s, attr)), "name": name,
                              "ok": self.hotkeys.last_results.get(action, True),
                              "fix": self._describe_key(self.hotkeys.last_suggestions.get(action, ""))}
                     for action, (attr, name) in HOTKEYS.items()},
            "update": {"state": self._update_state, "version": self._update.version, "size": self._update.size,
                       "notes": self._update.notes, "page": self._update.page_url} if self._update else None,
        }

    @staticmethod
    def _describe(t: WindowTarget) -> dict[str, Any]:
        return {"hwnd": t.hwnd, "app": t.process_name or "app", "title": t.title or t.class_name or "(untitled window)"}

    @staticmethod
    def _describe_key(key: str) -> dict[str, str]:
        return {"key": key, "label": display_hotkey(key) if key else ""}

    def _estimate(self) -> tuple[str, str]:
        """How often the macro runs, and how long that takes."""
        s, events = self.settings, self.macro.events
        one = self.macro.duration / max(0.05, s.speed)
        if s.run_limit_mode == "time":
            loops = max(1, int(s.run_duration // (one + s.loop_delay))) if events and one + s.loop_delay > 0 else 0
            return f"for {fmt_duration(s.run_duration)}", f"about {plural(loops, 'run')}" if loops else ""
        if s.repeat_count == 0:
            return "until you stop it", ""
        total = s.repeat_count * one + (s.repeat_count - 1) * s.loop_delay
        return plural(s.repeat_count, "time"), f"about {fmt_duration(total)}" if events else ""

    def library(self) -> list[dict[str, Any]]:
        found = []
        try:
            for path in MACROS_DIR.glob("*.json"):
                try:
                    found.append({"name": path.stem, "path": str(path), "changed": path.stat().st_mtime})
                except OSError:
                    continue
        except OSError:
            pass
        found.sort(key=lambda m: m["changed"], reverse=True)
        return found[:MAX_LISTED]

    # ================================================================== settings
    def cmd_hello(self, window: int = 0) -> dict[str, Any]:
        self.own_window = int(window)
        self._changed = self._rows_changed = True
        return {"library": self.library(), "folder": str(MACROS_DIR)}

    def cmd_set(self, **changes: Any) -> None:
        defaults = asdict(AppSettings())
        for name, value in changes.items():
            if name == "run_duration" and isinstance(value, str):
                value = parse_duration(value)
            if name not in defaults or name in PRIVATE_SETTINGS or name.startswith("hotkey_"):
                continue
            cleaned = _clean_setting(name, value, getattr(self.settings, name))
            if name == "speed":
                cleaned = round(round(cleaned / SPEED_STEP) * SPEED_STEP, 2)
            setattr(self.settings, name, cleaned)
        self._save_settings()

    def _save_settings(self) -> None:
        self._changed = True
        try:
            self.settings.save(SETTINGS_PATH)
        except OSError as exc:
            self.say(f"Couldn't save the settings: {exc}", "warn")

    def cmd_autostart(self, on: bool) -> dict[str, Any]:
        self._changed = True
        when = "when you log in" if IS_MAC else "with Windows"
        try:
            autostart.set_enabled(bool(on))
        except PermissionError:
            self.say("The system blocked the startup setting", "warn")
            return {"blocked": str(autostart.startup_folder())}
        except OSError as exc:
            self.say(f"Couldn't change the startup setting: {exc}", "warn")
            return {}
        self.say(f"Ghost will start {when}" if on else f"Ghost won't start {when}", "ok")
        return {}

    # ================================================================== windows to record and play in
    def cmd_windows(self) -> list[dict[str, Any]]:
        self._choices = list_visible_windows(exclude_pid=self.own_pid)
        for t in self._targets:
            if not any(w.hwnd == t.hwnd for w in self._choices):
                self._choices.insert(0, t)
        return [self._describe(t) for t in self._choices]

    def cmd_target(self, windows: list[int]) -> None:
        known = {t.hwnd: t for t in (*self._targets, *self._choices)}
        self._set_targets([known[h] for h in windows if h in known])

    def _set_targets(self, targets: list[WindowTarget]) -> None:
        self._targets = targets
        self.say(f"Ghost works in {self._targets_name()}" if targets else "Ghost works in every window", "ok")

    def _targets_name(self) -> str:
        names = [t.process_name or "app" for t in self._targets]
        return names[0] if len(names) == 1 else f"{len(names)} windows ({', '.join(dict.fromkeys(names))})"

    def cmd_pick(self) -> None:
        if not self._picking:
            self._picking = 4
            self._pick_tick()

    def _pick_tick(self) -> None:
        self._picking -= 1
        if self._picking:
            self.say(f"Click the window you want… {self._picking}", "accent")
            self.later(1, self._pick_tick)
            return
        self._target_current("That was Ghost itself. Try again and click another window")
        self.emit("window", "front")

    def _target_current(self, nothing: str = "Switch to the app you want, then press the shortcut") -> None:
        if self.recorder.is_recording or self.is_playing:
            return
        hwnd = get_foreground_root_window()
        target = get_window_target(hwnd) if hwnd else None
        if target is None or target.pid == self.own_pid:
            self.say(nothing, "warn")
            return
        self._set_targets([target])

    # ================================================================== shortcuts
    def _bind_hotkeys(self) -> None:
        s = self.settings
        self.hotkeys.set_hotkeys(s.hotkey_record, s.hotkey_play, s.hotkey_stop, s.hotkey_target)

    def _on_hotkeys(self) -> None:
        self._changed = True
        taken = [display_hotkey(getattr(self.settings, HOTKEYS[action][0]))
                 for action, ok in self.hotkeys.last_results.items() if not ok]
        if self._capturing or not taken:
            return
        if len(taken) == len(HOTKEYS):
            self.say("Another app has all of Ghost's shortcuts. Is a second Ghost open?", "warn")
        else:
            self.say(f"Another app uses {' and '.join(taken)}. Change it in Settings", "warn")

    def cmd_capture(self, action: str = "", code: str = "", mods: Optional[list[str]] = None) -> dict[str, Any]:
        """Start (action only), finish (with a key) or cancel (nothing) choosing a shortcut."""
        if not code:
            self._capturing = action in HOTKEYS
            self.hotkeys.set_suspended(self._capturing)
            return {}
        attr = HOTKEYS[action][0]
        held = [m for m in ("CTRL", "CMD", "ALT", "SHIFT") if m in (mods or [])]
        if code.startswith("Key") or code.startswith("Digit"):
            key = code[-1]
        elif code[:1] == "F" and code[1:].isdigit() and 1 <= int(code[1:]) <= 24:
            key = code
        elif code in NAMED_KEYS:
            key = NAMED_KEYS[code]
        else:
            return {"problem": "That key can't be used. Try an F-key or a combination."}
        if (len(key) == 1 or key == "SPACE") and not {"CTRL", "ALT", "CMD"} & set(held):
            names = "Control, Option or Command" if IS_MAC else "Ctrl or Alt"
            return {"problem": f"Letters, numbers and Space need {names} too, or you couldn't type them."}
        combo = canonical_hotkey("+".join([*held, key]))
        for other, (other_attr, name) in HOTKEYS.items():
            if other != action and canonical_hotkey(getattr(self.settings, other_attr)) == combo:
                return {"problem": f"{display_hotkey(combo)} is already used for {name}."}
        setattr(self.settings, attr, combo)
        self._capturing = False
        self._bind_hotkeys()
        self.hotkeys.set_suspended(False)
        self._save_settings()
        return {"done": True}

    def cmd_use_key(self, action: str) -> None:
        """Take the free shortcut Ghost suggested for one that another app has."""
        fix = self.hotkeys.last_suggestions.get(action)
        if fix:
            setattr(self.settings, HOTKEYS[action][0], fix)
            self._bind_hotkeys()
            self._save_settings()
            self.say(f"{HOTKEYS[action][1]} is now {display_hotkey(fix)}", "ok")

    # ================================================================== recording
    def _busy(self) -> bool:
        if self.recorder.is_recording or self.is_playing or self._countdown:
            self.say("Stop recording or playing first", "warn")
            return True
        return False

    def _unsaved(self, cmd: str, args: dict[str, Any], before: str) -> bool:
        """True if the window must first ask what to do with unsaved work. It then sends `cmd` again with force."""
        if not self.dirty or not self.macro.events:
            return False
        self.emit("confirm", {"cmd": cmd, "args": args, "before": before,
                              "name": self.file.stem if self.file else "This macro", "steps": len(self.steps.rows)})
        return True

    def cmd_record(self, force: bool = False) -> None:
        if self.is_playing:
            return
        self._cancel_countdown()
        if self.recorder.is_recording:
            events = self.recorder.stop()
            self._load(Macro(default_target=self._first_target, events=events), None, dirty=bool(events))
            if self.settings.minimize_on_record:
                self._show_after_run()
            return
        if not self._mac_allows("record") or (not force and self._unsaved("record", {}, "start a new recording")):
            return
        s = self.settings
        only_targets = s.record_scope == "target" and bool(self._targets)  # no window chosen = every window
        self._load(Macro(default_target=self._first_target), None)
        ignored = {s.hotkey_record, s.hotkey_play, s.hotkey_stop, s.hotkey_target}
        if s.minimize_on_record:
            self.emit("window", "minimize")
        try:
            self.recorder.start(target_window=self._first_target, extra_targets=self._targets[1:],
                                scope="target" if only_targets else "all",
                                record_mouse_moves=s.record_mouse_moves, ignored_hotkeys=ignored)
        except Exception as exc:
            self.emit("window", "front")
            self.say(f"Couldn't record: {exc}", "warn")

    @property
    def _first_target(self) -> Optional[WindowTarget]:
        return self._targets[0] if self._targets else None

    def _on_event(self, ev: MacroEvent) -> None:
        if self.recorder.is_recording:
            first = self.steps.append(ev)
            self._live_from = first if self._live_from is None else min(first, self._live_from)

    def _on_record_state(self, recording: bool) -> None:
        if recording:
            only = self.settings.record_scope == "target" and self._targets
            self.say(f"Recording in {self._targets_name()}" if only else "Recording every window", "rec")
        else:
            n = len(self.steps.rows)
            self.say(f"Recorded {plural(n, 'step')}" if n else "Nothing was recorded", "ok" if n else "info")

    def _mac_allows(self, what: str) -> bool:
        """macOS asks the user before an app may record or send input. Explain it instead of failing silently."""
        if not IS_MAC:
            return True
        if what == "record":
            allowed, ask = mac_backend.can_listen, mac_backend.ask_to_listen
            page, name, why = "ListenEvent", "Input Monitoring", "record your clicks and keys"
        else:
            allowed, ask = mac_backend.can_control, mac_backend.ask_to_control
            page, name, why = "Accessibility", "Accessibility", "click and type for you"
        if allowed():
            return True
        ask()  # puts Ghost in the list, so it only has to be switched on
        self.emit("window", "front")
        self.emit("permission", {"page": page, "name": name, "why": why})
        self.say(f"Allow Ghost in System Settings › {name}, then open it again", "warn")
        return False

    def cmd_open_privacy(self, page: str) -> None:
        if IS_MAC and page in ("ListenEvent", "Accessibility"):
            mac_backend.open_privacy_settings(page)

    # ================================================================== playing
    @property
    def is_playing(self) -> bool:
        """True while the macro is still running in any of the chosen windows."""
        return any(p.is_playing for p in (self.player, *self._extra_players))

    def cmd_play(self) -> None:
        if self.recorder.is_recording:
            return
        if self.is_playing:
            self._stop_players()
        elif self._countdown:
            self._cancel_countdown()
            self.say("Cancelled")
        elif not self.macro.events:
            self.say("Record or open a macro first", "warn")
        elif self._mac_allows("play"):
            if self.settings.minimize_on_play:
                self.emit("window", "minimize")
            self._countdown = int(self.settings.start_delay)
            if self._countdown:
                self._countdown_said(self._countdown)
            else:
                self._start_playback()

    def _countdown_said(self, left: int) -> None:
        if left != self._countdown:
            return  # cancelled, or started again
        if not left:
            self._start_playback()
            return
        self.say(f"Playing in {left}…", "accent")

        def tick() -> None:
            if self._countdown == left:
                self._countdown = left - 1
                self._countdown_said(left - 1) if left > 1 else self._start_playback()

        self.later(1, tick)

    def _cancel_countdown(self) -> None:
        self._countdown = 0
        self._changed = True

    def _start_playback(self) -> None:
        self._countdown = 0
        self._play_started = time.perf_counter()
        self._run_messages = []
        self._runs_left = int(self.player.start(macro=self.macro, settings=self.settings,
                                                override_target=self._first_target))
        # More windows chosen: play into each of them at the same time (background only:
        # Foreground uses the one real mouse, so it plays in the first window).
        self._extra_players = []
        if self.settings.playback_mode == "background":
            for t in self._targets[1:]:
                p = MacroPlayer(on_state_change=self._on_extra_state)
                self._runs_left += int(p.start(macro=self.macro, settings=self.settings, override_target=t))
                self._extra_players.append(p)

    def _on_extra_state(self, playing: bool, message: str) -> None:  # called from the player's thread
        if not playing:
            self.post(lambda: self._on_play_state(False, message))

    def _stop_players(self) -> None:
        players = (self.player, *self._extra_players)
        for p in players:  # tell all of them first, so none keeps going while another winds down
            p.request_stop()
        for p in players:
            p.stop()
        self._extra_players = [p for p in self._extra_players if p.is_playing]

    def cmd_stop(self) -> None:
        self._cancel_countdown()
        if self.recorder.is_recording:
            self.cmd_record()
        self._stop_players()

    def _on_progress(self, *where: int) -> None:  # called from the player's thread, often: only the newest counts
        waiting, self._progress = self._progress, where
        if waiting is None:
            self.later_flush()

    def later_flush(self) -> None:
        self.post(lambda: None)

    def _describe_progress(self) -> dict[str, Any]:
        (loop, loops, event, _total), self._progress = self._progress, None
        events = self.macro.events
        at = events[event - 1].timestamp - events[0].timestamp if 0 < event <= len(events) else 0.0
        s, left = self.settings, None
        if s.run_limit_mode == "time":
            left = max(0.0, s.run_duration - (time.perf_counter() - self._play_started))
        return {"row": self.steps.number(event - 1) - 1, "time": round(at, 3), "loop": loop, "loops": loops, "left": left}

    def _on_play_state(self, playing: bool, message: str) -> None:
        if playing:
            self.say("Playing in the background" if self.settings.playback_mode == "background" else "Playing", "ok")
            return
        # Each window reports its own end; the run is over when the last one has
        self._runs_left = max(0, self._runs_left - 1)
        self._run_messages.append(message)
        if self._runs_left:
            self.say(f"Still playing in {plural(self._runs_left, 'more window')}", "ok")
            return
        message = next((m for m in self._run_messages if m != "Playback complete."), message)
        self._run_messages = []
        self._progress = None
        self.say(message.rstrip("."), "ok" if message == "Playback complete." else "info")
        if message.startswith(("Playback complete", "Time limit")):
            if self.settings.on_finish == "notify":
                self.emit("notify", {"title": APP_NAME, "body": f"Finished: {message}"})
            elif self.settings.on_finish == "sound":
                self.emit("beep", None)
        if self.settings.minimize_on_play and not self.closing:
            self._show_after_run()

    def _show_after_run(self) -> None:
        """Bring Ghost back, but never pull the user away from the desktop they are on now."""
        elsewhere = bool(self.own_window) and not IS_MAC and is_on_other_desktop(self.own_window)
        self.emit("window", "quiet" if elsewhere else "front")

    # ================================================================== editing
    def _load(self, macro: Macro, file: Optional[Path], dirty: bool = False) -> None:
        self.macro, self.file, self.dirty = macro, file, dirty
        self._saved = None if dirty else macro.events
        self._undo.clear()
        self._redo.clear()
        self._show_events()

    def _show_events(self) -> None:
        self.steps.set_events(self.macro.events)
        self._changed = self._rows_changed = True

    def _change(self, events: list[MacroEvent]) -> None:
        """Every edit goes through here, so it can be undone."""
        self._undo.append(self.macro.events)
        del self._undo[:-MAX_UNDO]
        self._redo.clear()
        self.macro.events, self.dirty = events, True
        self._show_events()

    def cmd_undo(self) -> None:
        self._back(self._undo, self._redo, "Undone")

    def cmd_redo(self) -> None:
        self._back(self._redo, self._undo, "Done again")

    def _back(self, source: list, other: list, message: str) -> None:
        if source and not self._busy():
            other.append(self.macro.events)
            self.macro.events = source.pop()
            self.dirty = self.macro.events is not self._saved  # undone all the way back: nothing to save
            self._show_events()
            self.say(message)

    def cmd_delete(self, rows: list[int]) -> None:
        chosen = [self.steps.steps[r] for r in sorted(set(rows)) if 0 <= r < len(self.steps.steps)]
        if chosen and not self._busy():
            self._change(remove_steps(self.macro.events, chosen))
            self.say(f"Deleted {plural(len(chosen), 'step')}")

    def cmd_trim(self) -> None:
        if self._busy():
            return
        kept = [ev for ev in self.macro.events if ev.event_type != "mouse_move"]
        removed = len(self.macro.events) - len(kept)
        if removed:
            self._change(kept)
        self.say(f"Removed {plural(removed, 'mouse movement')}" if removed else "There are no mouse movements to remove")

    def cmd_step(self, row: int) -> dict[str, Any]:
        """What can be changed about a step."""
        events, step = self.macro.events, self.steps.steps[row]
        first, last = events[step.indices[0]], events[step.indices[-1]]
        length = step_length(events, step)
        now: dict[str, Any] = {"wait": round(wait_before(events, step), 3) if step.indices[0] else None,
                               "held": None if length is None else round(length, 3)}
        if first.event_type.startswith("mouse"):
            now.update(x=first.rel_x, y=first.rel_y)
            if first.button:
                now["button"] = first.button
            if step.mouse == "Drag":
                now.update(to_x=last.rel_x, to_y=last.rel_y)
            if first.scroll_dy:
                now["scroll"] = first.scroll_dy
        elif step.press:
            vk, modifiers = step_keys(events, step)
            now.update(vk=vk, modifiers=modifiers, key=key_label(events[step.press.indices[0]]))
        return now

    def cmd_key(self, vk: int) -> dict[str, Any]:
        """The name of a key pressed in the edit window."""
        return {"vk": vk, "key": key_label(MacroEvent(0, "key_down", **key_fields(vk)))} if is_key(vk) else {}

    def cmd_listen(self, on: bool) -> None:
        """While the edit window waits for a key, that key must not start or stop Ghost."""
        self._capturing = bool(on)
        self.hotkeys.set_suspended(self._capturing)

    def cmd_edit(self, row: int, **changes: Any) -> None:
        if self._busy():
            return
        now, events, step = self.cmd_step(row), self.macro.events, self.steps.steps[row]
        new = {k: v for k, v in changes.items() if k in now and now[k] is not None and v is not None and v != now[k]}

        def spot(x: str, y: str) -> tuple[int, int]:
            return max(0, int(new.get(x, now[x]))), max(0, int(new.get(y, now[y])))

        # Changes that keep every event where it is in the list come first: `step` still fits after them
        if "to_x" in new or "to_y" in new:
            end = spot("to_x", "to_y")
            events = set_end(events, step, end)
            if "x" in new or "y" in new:  # both ends: moving the start below takes the end along
                x, y = spot("x", "y")
                events = set_end(events, step, (max(0, end[0] - x + now["x"]), max(0, end[1] - y + now["y"])))
        if "x" in new or "y" in new:
            events = edit_step(events, step, None, spot("x", "y"))
        if new.get("button") in ("left", "right", "middle"):
            events = [replace(ev, button=new["button"]) if i in step.indices else ev for i, ev in enumerate(events)]
        if new.get("scroll"):
            i = step.indices[0]
            events = [*events[:i], replace(events[i], scroll_dy=max(-1000, min(1000, int(new["scroll"])))), *events[i + 1:]]
        if "held" in new:
            events = set_length(events, step, min(86400.0, max(0.0, float(new["held"]))))
        if "wait" in new:
            events = edit_step(events, step, min(86400.0, max(0.0, float(new["wait"]))))
        if ("vk" in new or "modifiers" in new) and is_key(int(new.get("vk", now["vk"]))):
            events = set_keys(events, step, int(new.get("vk", now["vk"])), list(new.get("modifiers", now["modifiers"])))
        if events is not self.macro.events:
            self._change(events)
            self.say(f"Changed step {row + 1}", "ok")

    def cmd_copy(self, rows: list[int]) -> None:
        """Copied steps stay ready to paste, also into another macro."""
        chosen = [self.steps.steps[r] for r in sorted(set(rows)) if 0 <= r < len(self.steps.steps)]
        if chosen and not self.recorder.is_recording:
            self._clip = copy_steps(self.macro.events, chosen)
            self.say(f"Copied {plural(len(chosen), 'step')}", "ok")

    def cmd_paste(self, row: Optional[int] = None, above: bool = False) -> dict[str, Any]:
        """Put the copied steps below (or above) a row, or at the end. Returns the new rows."""
        if self._clip is None or self._busy():
            return {}
        if len(self.macro.events) + len(self._clip.events) > MAX_MACRO_EVENTS:
            self.say("The macro would get too long", "warn")
            return {}
        step = self.steps.steps[row] if row is not None and 0 <= row < len(self.steps.steps) else None
        events, at = paste_steps(self.macro.events, self._clip, step, above)
        self._change(events)
        self.say(f"Pasted {plural(self._clip.steps, 'step')}", "ok")
        end = at + len(self._clip.events)
        return {"rows": [n for n, s in enumerate(self.steps.steps) if at <= s.indices[0] < end]}

    # ================================================================== files
    def cmd_new(self, force: bool = False) -> None:
        if not self._busy() and (force or not self._unsaved("new", {}, "start a new one")):
            self._load(Macro(default_target=self._first_target), None)
            self.say("Ready to record")

    def cmd_open(self, path: str, force: bool = False) -> None:
        if self._busy() or (not self.dirty and self.file == Path(path)):
            return
        if not force and self._unsaved("open", {"path": path}, "open another"):
            return
        try:
            macro = Macro.load(path)
        except Exception as exc:
            self.emit("problem", {"title": "Couldn't open the macro", "text": str(exc)})
            return
        self._load(macro, Path(path))
        self.say(f"Opened {Path(path).stem}")

    def cmd_save(self, path: str = "") -> dict[str, Any]:
        """Save into the open file, or a new one. {"ask": True} = the window must ask for a name first."""
        if self.recorder.is_recording or not self.macro.events:
            self.say("There is nothing to save yet", "warn")
            return {}
        target = Path(path) if path else self.file
        if target is None:
            MACROS_DIR.mkdir(parents=True, exist_ok=True)
            return {"ask": True}
        try:
            self.macro.name = target.stem
            self.macro.save(target)
        except (OSError, ValueError) as exc:
            self.emit("problem", {"title": "Couldn't save the macro", "text": str(exc)})
            return {}
        self.file, self.dirty, self._saved = target, False, self.macro.events
        self.emit("library", self.library())
        self.say(f"Saved {target.stem}", "ok")
        return {"saved": True}

    # ================================================================== updates
    def _auto_update_check(self) -> None:
        # Every time Ghost opens, then every 6 hours while it keeps running
        if self.settings.check_updates and self._update is None:
            self.cmd_check_updates(manual=False)
        self.later(6 * 3600, self._auto_update_check)

    def cmd_check_updates(self, manual: bool = True) -> None:
        if self._update_state in ("downloading", "installing"):
            return
        if TEST_BUILD:  # it doesn't know how new it is, and would offer to replace itself with an older release
            if manual:
                self.say("This is a test build, so it doesn't look for updates")
            return

        def work() -> None:
            info, error = None, ""
            try:
                info = updater.check_latest()
            except Exception:
                error = "Couldn't reach GitHub. Check your internet connection and try again."
            self.post(lambda: self._on_update(info, error, manual))

        threading.Thread(target=work, daemon=True).start()

    def _on_update(self, info: Optional[updater.UpdateInfo], error: str, manual: bool) -> None:
        if error:
            if manual:
                self.say(error, "warn")
            return
        self.settings.last_update_check = time.time()
        self._save_settings()
        if info is None:
            if manual:
                self.say(f"You have the newest version ({APP_VERSION})", "ok")
        elif manual or info.version != self.settings.skipped_version:
            self._update, self._update_state = info, "available"
            if not manual:
                self.emit("notify", {"title": f"{APP_NAME} {info.version} is available",
                                     "body": "Open Ghost to update. Your macros and settings stay."})

    def cmd_skip_update(self) -> None:
        if self._update and self._update_state == "available":
            self.settings.skipped_version = self._update.version
            self._update, self._update_state = None, ""
            self._save_settings()

    def cmd_update(self, force: bool = False) -> None:
        info = self._update
        if info is None or self._update_state != "available" or self._busy():
            return
        if not force and self._unsaved("update", {}, "update"):
            return
        self._update_state, self._changed = "downloading", True

        def work() -> None:
            try:
                path = updater.download(info, lambda f: self.emit("download", round(f, 3)), lambda: self.closing)
                self.post(lambda: self._install(path))
            except Exception as exc:
                text = str(exc) if isinstance(exc, RuntimeError) else "The download failed. Check your connection."
                self.post(lambda: self._update_failed(text))

        threading.Thread(target=work, daemon=True).start()

    def _install(self, path: Path) -> None:
        self._update_state, self._changed = "installing", True
        try:
            updater.run_installer(path)
        except Exception as exc:
            self._update_failed(f"{exc} You can download it from the website instead.")
            return
        self.later(0.25, lambda: self.cmd_quit(force=True))

    def _update_failed(self, text: str) -> None:
        self._update_state, self._changed = "available", True
        self.emit("problem", {"title": "Couldn't update", "text": text})

    # ================================================================== the end
    def cmd_quit(self, force: bool = False) -> None:
        if self.recorder.is_recording or self.is_playing:
            self.cmd_stop()
        if force or not self._unsaved("quit", {}, "quit"):
            self.shut_down()
            self.emit("bye", None)

    def shut_down(self) -> None:
        """Also when the window is gone: never leave a key held down or a hook behind."""
        self.closing = True
        self._countdown = 0
        self.recorder.stop()
        self._stop_players()
        self.hotkeys.stop()


def main() -> None:
    """Talk to the window over standard input and output until it goes away."""
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    sys.stdout = open(os.devnull, "w")  # nothing else may write into the conversation
    lock = threading.Lock()

    def emit(event: str, data: Any) -> None:
        line = json.dumps(data if not event else {"event": event, "data": data}, separators=(",", ":"))
        with lock:
            try:
                out.write(line + "\n")
                out.flush()
            except OSError:
                pass  # the window is gone; the end of the input says so too

    engine = Engine(emit, int(os.environ.get("GHOST_WINDOW_PID") or 0))

    def read() -> None:
        with os.fdopen(os.dup(0), "r", encoding="utf-8") as lines:
            for line in lines:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                engine.post(lambda m=message: engine.request(m))
        engine.post(engine.shut_down)

    engine.start()
    threading.Thread(target=read, daemon=True).start()
    if IS_MAC:
        _run_on_mac(engine)
    else:
        while not engine.closing:
            engine.run_pending(0.5)
    # End the whole process now, so no leftover thread keeps files locked (the installer needs them free)
    os._exit(0)


def _run_on_mac(engine: Engine) -> None:
    """macOS delivers shortcuts to an app's main event loop, so take turns with it."""
    import AppKit

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(2)  # no Dock icon and no menu: the window has those
    # Keep macOS from slowing Ghost down (App Nap); the Mac itself may still go to sleep
    activity = AppKit.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
        0x00EFFFFF | 0xFF00000000, "Playing and recording macros on time")
    app.finishLaunching()
    while activity is not None and not engine.closing:
        until = AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.02)
        event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
            0xFFFFFFFFFFFFFFFF, until, AppKit.NSDefaultRunLoopMode, True)
        if event is not None:
            app.sendEvent_(event)
        engine.run_pending()
