"""Hotkey names, and the global hotkey manager.

Windows: the official RegisterHotKey API. macOS: RegisterEventHotKey (mac_hotkeys.py). Unlike keyboard
hooks, neither intercepts or inspects general keystrokes when the app is idle.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Callable, Optional

from src.backend import IS_MAC, is_key_down

if IS_MAC:
    from src import mac_hotkeys
else:
    from src.win32_backend import MOD_NOREPEAT, PM_NOREMOVE, WM_APP, WM_HOTKEY, WM_QUIT, kernel32, user32

    WM_REBIND_HOTKEYS = WM_APP + 1
HOTKEY_ID_RECORD = 1
HOTKEY_ID_PLAY = 2
HOTKEY_ID_STOP = 3
HOTKEY_ID_TARGET = 4

# The numbers each system uses for modifiers
MOD_ALT, MOD_CONTROL, MOD_SHIFT = (0x0800, 0x1000, 0x0200) if IS_MAC else (0x0001, 0x0002, 0x0004)
MODIFIER_FLAGS = {"CTRL": MOD_CONTROL, "ALT": MOD_ALT, "SHIFT": MOD_SHIFT}
MODIFIER_ORDER = ("CTRL", "ALT", "SHIFT")
MODIFIER_VKS = {"CTRL": (0xA2, 0xA3), "ALT": (0xA4, 0xA5), "SHIFT": (0xA0, 0xA1)}
KIND_TO_HOTKEY = {"Ctrl": "CTRL", "Alt": "ALT", "Shift": "SHIFT", "Win": "CMD"}
if IS_MAC:  # Windows keeps its own key for itself; on a Mac, Command works in hotkeys
    MODIFIER_FLAGS["CMD"] = 0x0100
    MODIFIER_ORDER += ("CMD",)
    MODIFIER_VKS["CMD"] = (0x5B, 0x5C)

SPECIAL_VK_MAP: dict[str, int] = {
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "PAUSE": 0x13,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "SCROLLLOCK": 0x91,
    "SPACE": 0x20,
    **{f"F{i}": 0x70 + (i - 1) for i in range(1, 25)},
}

DISPLAY_NAMES = {"CTRL": "Ctrl", "ALT": "Alt", "SHIFT": "Shift", "PAGEUP": "PgUp", "PAGEDOWN": "PgDn",
                 "SCROLLLOCK": "ScrLk", "DELETE": "Del", "INSERT": "Ins", "ESCAPE": "Esc", "ESC": "Esc",
                 "PAUSE": "Pause", "HOME": "Home", "END": "End", "SPACE": "Space", "CMD": "Cmd"}
MAC_SYMBOLS = {"CTRL": "⌃", "ALT": "⌥", "SHIFT": "⇧", "CMD": "⌘"}  # as Mac menus show them: ⌃⌥R


def split_hotkey(name: str) -> tuple[list[str], str]:
    """'ctrl+shift+r' -> (['CTRL', 'SHIFT'], 'R'), with modifiers in canonical order."""
    parts = [p.strip().upper().replace("_", "") for p in name.split("+") if p.strip()]
    if not parts:
        return [], ""
    mods = {p for p in parts[:-1] if p in MODIFIER_FLAGS}
    return [m for m in MODIFIER_ORDER if m in mods], parts[-1]


def canonical_hotkey(name: str) -> str:
    mods, key = split_hotkey(name)
    return "+".join(mods + [key]) if key else ""


def display_hotkey(name: str) -> str:
    """'CTRL+SHIFT+R' -> 'Ctrl + Shift + R' for the UI."""
    mods, key = split_hotkey(name)
    if not key:
        return "—"
    if IS_MAC:
        return "".join(MAC_SYMBOLS[m] for m in mods) + DISPLAY_NAMES.get(key, key)
    return " + ".join(DISPLAY_NAMES.get(p, p) for p in mods + [key])


def hotkey_name_to_vk(name: str) -> int:
    """Convert a key name such as 'F9', 'ESC' or 'R' (no modifiers) to a virtual-key code."""
    key = split_hotkey(name)[1]
    if key in SPECIAL_VK_MAP:
        return SPECIAL_VK_MAP[key]
    if len(key) == 1 and ("A" <= key <= "Z" or "0" <= key <= "9"):
        return ord(key)
    return 0


def hotkey_modifiers(name: str) -> int:
    flags = 0
    for mod in split_hotkey(name)[0]:
        flags |= MODIFIER_FLAGS[mod]
    return flags


def held_modifier_combo(base_key: str) -> str:
    """Combine a base key with whichever modifier keys are physically held now."""
    held = [m for m in MODIFIER_ORDER if any(map(is_key_down, MODIFIER_VKS[m]))]
    return canonical_hotkey("+".join(held + [base_key]))


class GlobalHotkeyManager:
    """Listens for the configured hotkeys. This is the Windows one; the Mac's differs in a few methods."""

    def __init__(
        self,
        on_toggle_record: Callable[[], None],
        on_toggle_play: Callable[[], None],
        on_stop_all: Callable[[], None],
        on_registered: Optional[Callable[[dict[str, bool]], None]] = None,
        on_set_target: Optional[Callable[[], None]] = None,
    ) -> None:
        self.on_set_target = on_set_target
        self._hotkey_target = ""
        self.on_toggle_record = on_toggle_record
        self.on_toggle_play = on_toggle_play
        self.on_stop_all = on_stop_all
        # Called from the hotkey thread with {"record"|"play"|"stop": registered_ok}
        self.on_registered = on_registered
        self._suspended = False
        # Latest registration outcome, safe to poll from the UI thread
        self.last_results: dict[str, bool] = {}
        self.last_suggestions: dict[str, str] = {}
        self.results_version = 0

        self._lock = threading.Lock()
        self._hotkey_record = "F9"
        self._hotkey_play = "F10"
        self._hotkey_stop = "F12"
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._ready_event = threading.Event()

    def set_hotkeys(self, record_key: str, play_key: str, stop_key: str, target_key: str = "") -> None:
        with self._lock:
            self._hotkey_target = canonical_hotkey(target_key)
            self._hotkey_record = canonical_hotkey(record_key)
            self._hotkey_play = canonical_hotkey(play_key)
            self._hotkey_stop = canonical_hotkey(stop_key)
            tid = self._thread_id
        if tid:
            user32.PostThreadMessageW(tid, WM_REBIND_HOTKEYS, 0, 0)

    def set_suspended(self, suspended: bool) -> None:
        """Temporarily release all hotkeys (e.g. while the user is choosing a new key)."""
        with self._lock:
            self._suspended = suspended
            tid = self._thread_id
        if tid:
            user32.PostThreadMessageW(tid, WM_REBIND_HOTKEYS, 0, 0)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ready_event.clear()
            self._thread = threading.Thread(target=self._run_message_loop, daemon=True)
            self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def stop(self) -> None:
        with self._lock:
            tid = self._thread_id
            thread = self._thread
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        if thread and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.5)
        with self._lock:
            self._thread = None
            self._thread_id = 0

    def _register_all(self) -> None:
        self._unregister_all()
        with self._lock:
            if self._suspended:
                return
            bindings = [
                ("record", HOTKEY_ID_RECORD, self._hotkey_record),
                ("play", HOTKEY_ID_PLAY, self._hotkey_play),
                ("stop", HOTKEY_ID_STOP, self._hotkey_stop),
                ("target", HOTKEY_ID_TARGET, self._hotkey_target),
            ]
        results: dict[str, bool] = {}
        seen: set[tuple[int, int]] = set()
        for action, hk_id, name in bindings:
            vk, mods = hotkey_name_to_vk(name), hotkey_modifiers(name)
            ok = False
            if vk and (vk, mods) not in seen:
                seen.add((vk, mods))
                ok = self._register(hk_id, vk, mods)
            results[action] = ok
        # Find replacements for taken keys here, on the same thread that registers keys,
        # so the probe can never collide with a registration in progress.
        taken = {name for _a, _i, name in bindings}
        suggestions: dict[str, str] = {}
        for action, ok in results.items():
            if not ok:
                fix = suggest_free_hotkey(taken)
                if fix:
                    suggestions[action] = fix
                    taken.add(fix)  # give each taken key a different replacement
        with self._lock:
            self.last_results = dict(results)
            self.last_suggestions = suggestions
            self.results_version += 1
        if self.on_registered:
            try:
                self.on_registered(results)
            except Exception:
                pass

    def _register(self, hk_id: int, vk: int, mods: int) -> bool:
        return bool(user32.RegisterHotKey(None, hk_id, MOD_NOREPEAT | mods, vk))

    def _unregister_all(self) -> None:
        for hk_id in (HOTKEY_ID_RECORD, HOTKEY_ID_PLAY, HOTKEY_ID_STOP, HOTKEY_ID_TARGET):
            user32.UnregisterHotKey(None, hk_id)

    def _pressed(self, hk_id: int) -> None:
        if hk_id == HOTKEY_ID_RECORD:
            self.on_toggle_record()
        elif hk_id == HOTKEY_ID_PLAY:
            self.on_toggle_play()
        elif hk_id == HOTKEY_ID_STOP:
            self.on_stop_all()
        elif hk_id == HOTKEY_ID_TARGET and self.on_set_target:
            self.on_set_target()

    def _run_message_loop(self) -> None:
        msg = wintypes.MSG()
        # Ensure this thread's message queue exists before PostThreadMessageW is called
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        with self._lock:
            self._thread_id = int(kernel32.GetCurrentThreadId())
        self._register_all()
        self._ready_event.set()

        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_REBIND_HOTKEYS:
                    self._register_all()
                elif msg.message == WM_HOTKEY:
                    self._pressed(int(msg.wParam))
        finally:
            self._unregister_all()
            with self._lock:
                self._thread_id = 0


class _MacHotkeyManager(GlobalHotkeyManager):
    """The same on a Mac, where hotkeys belong to the main thread and need no thread of their own."""

    _running = False

    def set_hotkeys(self, record_key: str, play_key: str, stop_key: str, target_key: str = "") -> None:
        super().set_hotkeys(record_key, play_key, stop_key, target_key)
        if self._running:
            self._register_all()

    def set_suspended(self, suspended: bool) -> None:
        super().set_suspended(suspended)
        if self._running:
            self._register_all()

    def start(self) -> None:
        self._running = True
        self._register_all()

    def stop(self) -> None:
        self._running = False
        self._unregister_all()

    def _register(self, hk_id: int, vk: int, mods: int) -> bool:
        return mac_hotkeys.register(hk_id, vk, mods, lambda: self._pressed(hk_id))

    def _unregister_all(self) -> None:
        for hk_id in (HOTKEY_ID_RECORD, HOTKEY_ID_PLAY, HOTKEY_ID_STOP, HOTKEY_ID_TARGET):
            mac_hotkeys.unregister(hk_id)


if IS_MAC:
    GlobalHotkeyManager = _MacHotkeyManager  # type: ignore[misc]


def is_hotkey_free(name: str) -> bool:
    """True if no other program currently owns this key/combo (we test-register it briefly)."""
    vk, mods = hotkey_name_to_vk(name), hotkey_modifiers(name)
    if not vk:
        return False
    probe_id = 0xBF00
    if IS_MAC:  # macOS only refuses keys that Ghost itself has; it doesn't tell about other apps
        free = mac_hotkeys.register(probe_id, vk, mods, lambda: None)
        mac_hotkeys.unregister(probe_id)
        return free
    if user32.RegisterHotKey(None, probe_id, MOD_NOREPEAT | mods, vk):
        user32.UnregisterHotKey(None, probe_id)
        return True
    return False


SUGGESTED_KEYS = ("F8", "F7", "F6", "F11", "PAUSE", "SCROLLLOCK", "CTRL+F9", "CTRL+F10", "CTRL+F12",
                  "CTRL+ALT+R", "CTRL+ALT+P", "CTRL+ALT+S", "CTRL+ALT+T", "CTRL+SHIFT+F12")


def suggest_free_hotkey(taken: set[str]) -> str:
    """First suggestion that nobody (us or another app) is using right now."""
    used = {canonical_hotkey(t) for t in taken}
    for name in SUGGESTED_KEYS:
        if name not in used and is_hotkey_free(name):
            return name
    return ""
