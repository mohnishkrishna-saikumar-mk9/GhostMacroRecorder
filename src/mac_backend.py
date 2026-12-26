"""macOS windows, permissions and input: the Mac counterpart of win32_backend.py.

It offers the same functions, so the recorder, player and interface don't need to know which system
they run on. A "hwnd" here is a Mac window number. Positions are in points from the window's top-left
corner (title bar included), because macOS doesn't tell other apps where a window's content starts.
"""

from __future__ import annotations

import functools
import os
import subprocess
import threading
import time
from typing import Any, Callable, Optional

from AppKit import NSEvent, NSRunningApplication, NSWindow, NSWorkspace
from ApplicationServices import (
    AXIsProcessTrusted,
    AXIsProcessTrustedWithOptions,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    AXUIElementSetMessagingTimeout,
    AXValueGetValue,
    kAXTrustedCheckOptionPrompt,
    kAXValueCGPointType,
    kAXValueCGSizeType,
)
import objc
import Quartz

from src.mac_keys import (
    FLAG_COMMAND, FLAG_CONTROL, FLAG_OPTION, FLAG_SHIFT, FROM_VK, MODIFIER_FLAG, SIDE_FLAG, Button,
    key_from_event, modifier_is_down,
)
from src.models import WindowTarget

MK_LBUTTON, MK_RBUTTON, MK_MBUTTON = 1, 2, 16  # same values as on Windows

MENU_LAYER = 101
MODAL_LAYER = 8
SMALLEST_WINDOW = 40  # points; smaller ones are helper windows nobody sees
SENSITIVE_PROCESSES = frozenset({
    "securityagent", "coreauthui", "coreautha", "loginwindow", "screensaverengine", "keychain access", "passwords",
    "1password", "bitwarden", "lastpass", "dashlane", "keepassxc", "keeper password manager",
})

# Event fields that say which window an event is for. Quartz documents the names, not every version exports them.
FIELD_WINDOW = 91  # kCGMouseEventWindowUnderMousePointer
FIELD_WINDOW_HANDLER = 92  # kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent


def _pooled(fn):
    """Free Objective-C temporaries after each call: the player and listener threads run for hours."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with objc.autorelease_pool():
            return fn(*args, **kwargs)

    return wrapper


def enable_dpi_awareness() -> None:
    """Nothing to do: macOS and Qt both count in points."""


# ---------------------------------------------------------------- permissions
def can_control() -> bool:
    """Accessibility: needed to click, type and bring windows forward."""
    return bool(AXIsProcessTrusted())


def can_listen() -> bool:
    """Input Monitoring: needed to record clicks and keys."""
    return bool(Quartz.CGPreflightListenEventAccess())


def ask_to_control() -> None:
    AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})


def ask_to_listen() -> None:
    Quartz.CGRequestListenEventAccess()


def open_privacy_settings(page: str) -> None:
    """page: 'Accessibility' or 'ListenEvent' (Input Monitoring)."""
    subprocess.Popen(["open", f"x-apple.systempreferences:com.apple.preference.security?Privacy_{page}"])


# ---------------------------------------------------------------- windows
def _query(options: int, window: int = 0) -> list[dict]:
    return list(Quartz.CGWindowListCopyWindowInfo(options, window) or [])


def _on_screen() -> list[dict]:
    """Windows on the Space in view, front to back."""
    return _query(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements)


def _info(hwnd: int) -> Optional[dict]:
    if not hwnd:
        return None
    for options in (Quartz.kCGWindowListOptionIncludingWindow, Quartz.kCGWindowListOptionAll):
        for win in _query(options, int(hwnd) if options == Quartz.kCGWindowListOptionIncludingWindow else 0):
            if int(win["kCGWindowNumber"]) == int(hwnd):
                return win
    return None


def _bounds(win: Optional[dict]) -> tuple[int, int, int, int]:
    if not win:
        return 0, 0, 0, 0
    b = win["kCGWindowBounds"]
    return int(b["X"]), int(b["Y"]), int(b["Width"]), int(b["Height"])


def _layer(win: dict) -> int:
    return int(win.get("kCGWindowLayer", 0))


def _pid(win: dict) -> int:
    return int(win.get("kCGWindowOwnerPID", 0))


def _attribute(element: Any, name: str) -> Any:
    err, value = AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


def _frame(element: Any) -> Optional[tuple[int, int, int, int]]:
    position, size = _attribute(element, "AXPosition"), _attribute(element, "AXSize")
    if position is None or size is None:
        return None
    ok_p, point = AXValueGetValue(position, kAXValueCGPointType, None)
    ok_s, extent = AXValueGetValue(size, kAXValueCGSizeType, None)
    return (int(point.x), int(point.y), int(extent.width), int(extent.height)) if ok_p and ok_s else None


def _application(pid: int) -> Any:
    app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.3)  # an app that hangs must not hang Ghost
    return app


def _accessible_windows(pid: int) -> list[tuple[Any, tuple[int, int, int, int]]]:
    """An app's windows and their sheets (dialogs attached to a window), with their frames."""
    if pid == os.getpid() or not can_control():  # asking our own window from another thread isn't safe
        return []
    found = []
    for window in _attribute(_application(pid), "AXWindows") or []:
        sheets = [c for c in _attribute(window, "AXChildren") or [] if _attribute(c, "AXRole") == "AXSheet"]
        for element in (window, *sheets):
            frame = _frame(element)
            if frame:
                found.append((element, frame))
    return found


def _accessible(win: dict, windows: Optional[list] = None) -> Any:
    """The accessibility element of a window: the one in the same place, then the same title."""
    x, y, w, h = _bounds(win)
    windows = _accessible_windows(_pid(win)) if windows is None else windows
    same_place = [el for el, f in windows
                  if abs(f[0] - x) <= 2 and abs(f[1] - y) <= 2 and abs(f[2] - w) <= 2 and abs(f[3] - h) <= 2]
    title = str(win.get("kCGWindowName") or "")
    if title and len(same_place) != 1:
        named = [el for el, _f in windows if _attribute(el, "AXTitle") == title]
        both = [el for el in same_place if el in named]
        if both or not same_place:
            return (both or named or [None])[0]
    return same_place[0] if same_place else None


def _describe(win: dict, windows: Optional[list] = None) -> WindowTarget:
    """Everything known about a window. The title needs only the Accessibility permission this way."""
    title, kind = str(win.get("kCGWindowName") or ""), ""
    if _layer(win) >= MENU_LAYER:
        kind = "Menu"
    else:
        element = _accessible(win, windows)
        if element is not None:
            title = str(_attribute(element, "AXTitle") or "") or title
            role = _attribute(element, "AXRole")
            kind = str(role if role == "AXSheet" else _attribute(element, "AXSubrole") or role or "")
    _x, _y, w, h = _bounds(win)
    return WindowTarget(hwnd=int(win["kCGWindowNumber"]), title=title, process_name=_owner(win), class_name=kind,
                        pid=_pid(win), client_width=w, client_height=h,
                        popup=_layer(win) > 0 or kind in ("AXSheet", "AXDialog", "AXSystemDialog"))


def _owner(win: dict) -> str:
    return str(win.get("kCGWindowOwnerName") or "")


@_pooled
def get_process_info(hwnd: int) -> tuple[int, str]:
    win = _info(hwnd)
    return (_pid(win), _owner(win)) if win else (0, "")


@_pooled
def get_client_size(hwnd: int) -> tuple[int, int]:
    return _bounds(_info(hwnd))[2:]


@_pooled
def screen_to_client(hwnd: int, sx: int, sy: int) -> tuple[int, int]:
    x, y, _w, _h = _bounds(_info(hwnd))
    return int(sx) - x, int(sy) - y


@_pooled
def client_to_screen(hwnd: int, cx: int, cy: int) -> tuple[int, int]:
    x, y, _w, _h = _bounds(_info(hwnd))
    return x + int(cx), y + int(cy)


@_pooled
def window_exists(hwnd: int) -> bool:
    return _info(hwnd) is not None


def is_sensitive_window(hwnd: int, process_name: str = "") -> bool:
    """Login prompts and password managers. In password boxes macOS itself hides the keys from every recorder."""
    return (process_name or get_process_info(hwnd)[1]).lower() in SENSITIVE_PROCESSES


@_pooled
def get_window_target(hwnd: int) -> Optional[WindowTarget]:
    win = _info(hwnd)
    return _describe(win) if win else None


@_pooled
def get_root_window_at_point(sx: int, sy: int) -> int:
    """The window that a click at this point goes to."""
    height = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height
    # Cocoa counts from the bottom of the main screen
    hwnd = int(NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_((float(sx), height - float(sy)), 0))
    if hwnd > 0:
        return hwnd
    for win in _on_screen():
        x, y, w, h = _bounds(win)
        if x <= sx < x + w and y <= sy < y + h and win.get("kCGWindowAlpha", 1) > 0:
            return int(win["kCGWindowNumber"])
    return 0


def _front_pid() -> int:
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return int(app.processIdentifier()) if app else 0


@_pooled
def get_foreground_root_window() -> int:
    """The window that gets the keys: the front one of the active app."""
    pid = _front_pid()
    for win in _on_screen():
        if _pid(win) == pid and _layer(win) in (0, MODAL_LAYER) and win.get("kCGWindowAlpha", 1) > 0:
            return int(win["kCGWindowNumber"])
    return 0


@_pooled
def is_on_other_desktop(hwnd: int) -> bool:
    """True for a window on a Space that isn't in view."""
    win = _info(hwnd)
    if not win or win.get("kCGWindowIsOnscreen"):
        return False
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(_pid(win))
    if app is None or app.isHidden():
        return False
    element = _accessible(win)
    return not (element is not None and _attribute(element, "AXMinimized"))


@_pooled
def list_visible_windows(exclude_pid: Optional[int] = None) -> list[WindowTarget]:
    """Windows of ordinary apps, front first. One on another Space or minimized is listed if its title is known."""
    regular: dict[int, bool] = {}
    accessible: dict[int, list] = {}
    found = []
    for win in _query(Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements):
        pid = _pid(win)
        if pid == exclude_pid or _layer(win) != 0 or win.get("kCGWindowAlpha", 1) <= 0:
            continue
        if min(_bounds(win)[2:]) < SMALLEST_WINDOW:
            continue
        if pid not in regular:
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            regular[pid] = app is not None and app.activationPolicy() == 0  # has a Dock icon
        if not regular[pid]:
            continue
        if pid not in accessible:
            accessible[pid] = _accessible_windows(pid)
        target = _describe(win, accessible[pid])
        shown = bool(win.get("kCGWindowIsOnscreen"))
        if target.class_name != "AXSheet" and (shown or target.title):
            found.append((not shown, target))
    found.sort(key=lambda item: item[0])  # stable: keeps front to back
    return [target for _off, target in found]


@_pooled
def is_window_matching_target(candidate_hwnd: int, target: WindowTarget) -> bool:
    """Whether a window is the chosen one, or a menu or dialog of its app.

    macOS doesn't say which window a dialog belongs to, so with two windows of one app its dialogs count for both.
    """
    if not candidate_hwnd or not target:
        return False
    if candidate_hwnd == target.hwnd:
        return True
    candidate = get_window_target(candidate_hwnd)
    if candidate is None:
        return False
    if target.hwnd and window_exists(target.hwnd):
        return candidate.popup and candidate.pid == get_process_info(target.hwnd)[0]
    if target.pid and candidate.pid == target.pid and candidate.process_name == target.process_name:
        return True
    same_app = bool(target.process_name) and candidate.process_name.lower() == target.process_name.lower()
    return same_app and (not target.title or candidate.title == target.title)


def _is_same_window(hwnd: int, target: WindowTarget) -> bool:
    """Window numbers are reused after a restart, so a saved one can belong to a different app."""
    now = get_window_target(hwnd)
    if now is None or (target.process_name and now.process_name.lower() != target.process_name.lower()):
        return False
    return not target.pid or now.pid == target.pid or now.title == target.title


@_pooled
def resolve_target_hwnd(target: Optional[WindowTarget], exclude_pid: Optional[int] = None) -> int:
    """Find the open window that matches a recorded one."""
    if not target:
        return 0
    if target.hwnd and _is_same_window(target.hwnd, target):
        return int(target.hwnd)
    app = target.process_name.lower()
    windows = [w for w in list_visible_windows(exclude_pid) if app and w.process_name.lower() == app]
    return next((w.hwnd for w in windows if w.title == target.title), windows[0].hwnd if windows else 0)


@_pooled
def find_popup(target: WindowTarget, main_hwnd: int, loose: bool = False, known: int = 0) -> int:
    """Find the open menu or dialog that matches a recorded one, in the app of main_hwnd (0 = the recorded app)."""
    pid = get_process_info(main_hwnd)[0] if main_hwnd else 0

    def belongs(win: dict) -> bool:
        if int(win["kCGWindowNumber"]) == main_hwnd:
            return False
        return _pid(win) == pid if main_hwnd else _owner(win).lower() == target.process_name.lower()

    open_now = [w for w in _on_screen() if belongs(w)]
    if known and any(int(w["kCGWindowNumber"]) == known for w in open_now):
        return known
    found = [p for p in map(_describe, open_now) if p.popup and min(p.client_width, p.client_height) > 0]
    found.sort(key=lambda p: abs(p.client_width - target.client_width) + abs(p.client_height - target.client_height))
    same_kind = [p for p in found if p.class_name == target.class_name]
    matches = [p for p in same_kind if p.hwnd == target.hwnd] + [p for p in same_kind if p.title == target.title]
    if loose:
        matches += same_kind + [p for p in found if target.title and p.title == target.title]
    return matches[0].hwnd if matches else 0


# ---------------------------------------------------------------- recording
def is_key_down(vk: int) -> bool:
    code = FROM_VK.get(vk)
    return code is not None and bool(
        Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateCombinedSessionState, code))


class InputListener:
    """Watches clicks, scrolling and keys in every app while recording. It can only look, never change or block."""

    _BUTTONS = {
        Quartz.kCGEventLeftMouseDown: (Button.left, True), Quartz.kCGEventLeftMouseUp: (Button.left, False),
        Quartz.kCGEventRightMouseDown: (Button.right, True), Quartz.kCGEventRightMouseUp: (Button.right, False),
        Quartz.kCGEventOtherMouseDown: (Button.middle, True), Quartz.kCGEventOtherMouseUp: (Button.middle, False),
    }
    _MOVES = frozenset({Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDragged,
                        Quartz.kCGEventRightMouseDragged, Quartz.kCGEventOtherMouseDragged})
    _KEYS = frozenset({Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp, Quartz.kCGEventFlagsChanged})

    def __init__(self, on_move: Callable, on_click: Callable, on_scroll: Callable,
                 on_press: Callable, on_release: Callable) -> None:
        self.on_move, self.on_click, self.on_scroll = on_move, on_click, on_scroll
        self.on_press, self.on_release = on_press, on_release
        self._ready = threading.Event()
        self._tap = self._loop = None
        self._stopping = False
        self._scrolled = 0.0  # trackpad movement that doesn't make a whole step yet
        self._modifiers: set[int] = set()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(timeout=3.0)
        if self._tap is None:
            self._stopping = True
            raise RuntimeError("macOS didn't let Ghost see clicks and keys. Allow it in System Settings › "
                               "Privacy & Security › Input Monitoring, then quit Ghost and open it again.")

    def stop(self) -> None:
        self._stopping = True
        if self._tap is not None:
            Quartz.CGEventTapEnable(self._tap, False)
        if self._loop is not None:
            Quartz.CFRunLoopStop(self._loop)

    def _run(self) -> None:
        with objc.autorelease_pool():
            mask = 0
            for kind in (*self._BUTTONS, *self._MOVES, *self._KEYS, Quartz.kCGEventScrollWheel):
                mask |= 1 << kind
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                          Quartz.kCGEventTapOptionListenOnly, mask, self._callback, None)
            if tap is None:
                self._ready.set()
                return
            source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            self._loop = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(self._loop, source, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            self._tap = tap
            self._ready.set()
        while not self._stopping:
            with objc.autorelease_pool():
                Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.5, False)
        Quartz.CFMachPortInvalidate(tap)

    def _callback(self, _proxy, kind, event, _refcon):
        try:
            if kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if not self._stopping:
                    Quartz.CGEventTapEnable(self._tap, True)
            elif not self._stopping:
                self.handle(kind, event)
        except Exception:
            pass  # one odd event must not end the recording
        return event

    def handle(self, kind: int, event: Any) -> None:
        if kind in self._KEYS:
            self._handle_key(kind, event)
            return
        x, y = Quartz.CGEventGetLocation(event)
        if kind in self._MOVES:
            self.on_move(x, y)
        elif kind in self._BUTTONS:
            button, down = self._BUTTONS[kind]
            self.on_click(x, y, button, down)
        elif kind == Quartz.kCGEventScrollWheel:
            steps = self._scroll_steps(event)
            if steps:
                self.on_scroll(x, y, 0, steps)

    def _scroll_steps(self, event: Any) -> int:
        def field(name: int) -> int:
            return Quartz.CGEventGetIntegerValueField(event, name)

        if not field(Quartz.kCGScrollWheelEventIsContinuous):
            return field(Quartz.kCGScrollWheelEventDeltaAxis1)
        # Trackpads and Magic Mouse send many tiny movements: add them up to whole lines of 10 points
        moved = field(Quartz.kCGScrollWheelEventPointDeltaAxis1) / 10
        if moved * self._scrolled < 0:
            self._scrolled = 0.0  # changed direction
        self._scrolled += moved
        steps = int(self._scrolled)
        self._scrolled -= steps
        return steps

    def _handle_key(self, kind: int, event: Any) -> None:
        code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
        if kind == Quartz.kCGEventFlagsChanged:
            if code not in SIDE_FLAG:
                return  # Caps Lock and Fn
            down = modifier_is_down(code, Quartz.CGEventGetFlags(event), code in self._modifiers)
            (self._modifiers.add if down else self._modifiers.discard)(code)
            text = ""
        else:
            down = kind == Quartz.kCGEventKeyDown
            _length, text = Quartz.CGEventKeyboardGetUnicodeString(event, 8, None, None)
        key = key_from_event(code, text or "")
        if key is not None:
            (self.on_press if down else self.on_release)(key)


# ---------------------------------------------------------------- playback
_MOUSE = {
    "left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGEventLeftMouseDragged,
             Quartz.kCGMouseButtonLeft),
    "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGEventRightMouseDragged,
              Quartz.kCGMouseButtonRight),
    "middle": (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp, Quartz.kCGEventOtherMouseDragged,
               Quartz.kCGMouseButtonCenter),
}
_KEEP_FLAGS = 0x800000 | 0x200000  # Fn and number pad: macOS marks arrows and F-keys with these itself


class MacBackend:
    """Sends events to one app (Background) or like a real mouse and keyboard (Foreground)."""

    def __init__(self) -> None:
        self._modifiers: dict[int, set[int]] = {}  # window (0: the real keyboard) -> modifiers held there
        self._buttons: dict[int, str] = {}  # window (0: the real mouse) -> button held there
        self._points: dict[int, tuple[int, int]] = {}  # where each of those mice is
        self._clicks: dict[int, tuple[float, tuple[int, int], str, int]] = {}  # last press, to notice double-clicks
        self._refused: set[int] = set()  # windows that didn't come forward: don't wait for them every time
        # A private source: keys the user holds elsewhere don't mix into background clicks
        self._private = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        self._real = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)

    # -------- shared by both modes: window 0 means the real mouse and keyboard
    def _source(self, window: int) -> Any:
        return self._private if window else self._real

    def _flags(self, window: int) -> int:
        flags = 0
        for held_in, keys in list(self._modifiers.items()):
            if bool(held_in) != bool(window):
                continue
            if held_in not in (0, window) and not window_exists(held_in):
                del self._modifiers[held_in]  # closed with the key still down
                continue
            for vk in keys:
                flags |= MODIFIER_FLAG[vk]
        return flags

    def _send(self, event: Any, window: int) -> bool:
        if event is None:
            return False
        if not window:
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            return True
        pid = get_process_info(window)[0]
        if not pid:
            return False
        Quartz.CGEventPostToPid(pid, event)
        return True

    def _mouse_event(self, window: int, kind: int, button: int, point: tuple[int, int], clicks: int) -> Any:
        """One mouse event at a screen point. For a background window it also names that window."""
        event = None
        if window:
            x, y, _w, height = _bounds(_info(window))
            made = NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(  # noqa: E501
                kind, (point[0] - x, height - (point[1] - y)), 0, time.monotonic(), window, None, 0, clicks, 1.0)
            event = made.CGEvent() if made is not None else None
        if event is None:
            event = Quartz.CGEventCreateMouseEvent(self._source(window), kind, point, button)
        if event is None:
            return None
        Quartz.CGEventSetLocation(event, point)
        Quartz.CGEventSetFlags(event, self._flags(window))
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventButtonNumber, button)
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
        if window:
            Quartz.CGEventSetIntegerValueField(event, FIELD_WINDOW, window)
            Quartz.CGEventSetIntegerValueField(event, FIELD_WINDOW_HANDLER, window)
        return event

    def _move(self, window: int, point: tuple[int, int]) -> bool:
        held = self._buttons.get(window)
        if held:  # with a button down it is a drag
            _down, _up, kind, button = _MOUSE[held]
        else:
            kind, button = Quartz.kCGEventMouseMoved, 0
        self._points[window] = point
        return self._send(self._mouse_event(window, kind, button, point, 1 if held else 0), window)

    def _click(self, window: int, point: tuple[int, int], name: str, down: bool) -> bool:
        name = name.lower()
        if name not in _MOUSE:
            return False
        press, release, _drag, button = _MOUSE[name]
        if self._points.get(window) != point:
            self._move(window, point)  # apps expect the mouse to arrive before it clicks or lets go
        when, where, last, count = self._clicks.get(window, (0.0, (0, 0), "", 0))
        if down:
            now = time.monotonic()
            near = abs(point[0] - where[0]) <= 4 and abs(point[1] - where[1]) <= 4
            count = count + 1 if last == name and near and now - when <= NSEvent.doubleClickInterval() else 1
            self._clicks[window] = (now, point, name, count)
            self._buttons[window] = name
        elif self._buttons.get(window) == name:
            del self._buttons[window]
        return self._send(self._mouse_event(window, press if down else release, button, point, max(1, count)), window)

    def _scroll(self, window: int, point: tuple[int, int], steps: int) -> bool:
        event = Quartz.CGEventCreateScrollWheelEvent(self._source(window), Quartz.kCGScrollEventUnitLine, 1, int(steps))
        if event is None:
            return False
        Quartz.CGEventSetLocation(event, point)
        Quartz.CGEventSetFlags(event, self._flags(window))
        if window:
            Quartz.CGEventSetIntegerValueField(event, FIELD_WINDOW, window)
            Quartz.CGEventSetIntegerValueField(event, FIELD_WINDOW_HANDLER, window)
        return self._send(event, window)

    def _key(self, window: int, vk: int, char: str, down: bool, extra_flags: int = 0) -> bool:
        code = FROM_VK.get(vk)
        text = char if len(char) == 1 and ord(char) >= 32 else ""
        if code is None and not text:
            return False
        if vk in MODIFIER_FLAG:
            held = self._modifiers.setdefault(window, set())
            (held.add if down else held.discard)(vk)
        event = Quartz.CGEventCreateKeyboardEvent(self._source(window), code or 0, down)
        if event is None:
            return False
        flags = self._flags(window) | extra_flags
        Quartz.CGEventSetFlags(event, (Quartz.CGEventGetFlags(event) & _KEEP_FLAGS) | flags)
        if text and vk not in MODIFIER_FLAG and not flags & (FLAG_CONTROL | FLAG_COMMAND):
            # The recorded character, whatever keyboard layout is active now
            Quartz.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
        return self._send(event, window)

    # -------- background
    @_pooled
    def send_background_mouse_move(self, top_hwnd: int, rel_x: int, rel_y: int, buttons_mask: int = 0) -> bool:
        return window_exists(top_hwnd) and self._move(top_hwnd, client_to_screen(top_hwnd, rel_x, rel_y))

    @_pooled
    def send_background_mouse_button(self, top_hwnd: int, rel_x: int, rel_y: int, button: str, down: bool) -> bool:
        return window_exists(top_hwnd) and self._click(top_hwnd, client_to_screen(top_hwnd, rel_x, rel_y), button, down)

    @_pooled
    def send_background_mouse_scroll(self, top_hwnd: int, rel_x: int, rel_y: int, delta_y: int) -> bool:
        return window_exists(top_hwnd) and self._scroll(top_hwnd, client_to_screen(top_hwnd, rel_x, rel_y), delta_y)

    @_pooled
    def send_background_key(self, top_hwnd: int, vk_code: int, scan_code: int = 0, is_extended: bool = False,
                            down: bool = True, char: str = "", last_click_client: Optional[tuple[int, int]] = None,
                            ctrl_held: bool = False, alt_held: bool = False, shift_held: bool = False) -> bool:
        if not window_exists(top_hwnd):
            return False
        held = 0
        if vk_code not in MODIFIER_FLAG:  # also those pressed in another window of the app
            held = ((FLAG_CONTROL if ctrl_held else 0) | (FLAG_OPTION if alt_held else 0)
                    | (FLAG_SHIFT if shift_held else 0))
        return self._key(top_hwnd, vk_code, char, down, held)

    # -------- foreground
    @_pooled
    def activate_window(self, hwnd: int, mouse: bool = False) -> bool:
        """Bring a window to the front. False if macOS didn't do it."""
        win = _info(hwnd)
        if win is None:
            return False
        if _layer(win) > 0 or get_foreground_root_window() == int(hwnd):  # menus are in front already
            self._refused.discard(hwnd)
            return True
        pid = _pid(win)
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and app.isHidden():
            app.unhide()
        element = _accessible(win)
        if element is not None:
            if _attribute(element, "AXMinimized"):
                AXUIElementSetAttributeValue(element, "AXMinimized", False)
            AXUIElementPerformAction(element, "AXRaise")
        AXUIElementSetAttributeValue(_application(pid), "AXFrontmost", True)
        if app is not None:
            app.activateWithOptions_(2)  # NSApplicationActivateIgnoringOtherApps
        end = time.monotonic() + (0.0 if hwnd in self._refused else 1.0)
        while get_foreground_root_window() != int(hwnd):
            if time.monotonic() >= end:
                self._refused.add(hwnd)
                return False
            time.sleep(0.02)
        self._refused.discard(hwnd)
        return True

    def is_on_other_desktop(self, hwnd: int) -> bool:
        return is_on_other_desktop(hwnd)

    @_pooled
    def send_foreground_mouse_move(self, sx: int, sy: int) -> bool:
        return self._move(0, (int(sx), int(sy)))

    @_pooled
    def send_foreground_mouse_button(self, sx: int, sy: int, button: str, down: bool) -> bool:
        self._points.pop(0, None)  # the user may have moved the real mouse since
        return self._click(0, (int(sx), int(sy)), button, down)

    @_pooled
    def send_foreground_mouse_scroll(self, sx: int, sy: int, delta_y: int) -> bool:
        self._move(0, (int(sx), int(sy)))
        return self._scroll(0, (int(sx), int(sy)), delta_y)

    @_pooled
    def send_foreground_key(self, vk_code: int, scan_code: int = 0, is_extended: bool = False, down: bool = True,
                            char: str = "") -> bool:
        return self._key(0, vk_code, char, down)
