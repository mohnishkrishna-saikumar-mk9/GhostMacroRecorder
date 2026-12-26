"""The logic of the Mac backend against a pretend macOS, so it is tested on Windows too."""

from __future__ import annotations

import contextlib
import importlib
import sys
import types
from types import SimpleNamespace

import pytest

from src.models import WindowTarget

EVENTS = dict(LeftMouseDown=1, LeftMouseUp=2, RightMouseDown=3, RightMouseUp=4, MouseMoved=5, LeftMouseDragged=6,
              RightMouseDragged=7, KeyDown=10, KeyUp=11, FlagsChanged=12, ScrollWheel=22, OtherMouseDown=25,
              OtherMouseUp=26, OtherMouseDragged=27)
CTRL, SHIFT, CMD = 0xA2, 0xA0, 0x5B


class Event:
    def __init__(self, kind, **fields):
        self.kind, self.flags, self.point, self.text, self.fields = kind, 0, (0, 0), "", dict(fields)


class World:
    """Windows front to back, who is in front, and everything that was sent."""

    def __init__(self) -> None:
        self.windows, self.sent, self.front, self.refuse = [], [], 0, False

    def add(self, number, pid, app, title="", layer=0, bounds=(0, 0, 200, 100), on=True, kind="AXStandardWindow"):
        x, y, w, h = bounds
        win = {"kCGWindowNumber": number, "kCGWindowOwnerPID": pid, "kCGWindowOwnerName": app, "kCGWindowLayer": layer,
               "kCGWindowAlpha": 1, "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h}, "title": title,
               "kind": kind}
        if on:
            win["kCGWindowIsOnscreen"] = True
        self.windows.append(win)
        return number


@pytest.fixture
def mac(monkeypatch):
    world = World()
    q = types.ModuleType("Quartz")
    for name, value in EVENTS.items():
        setattr(q, f"kCGEvent{name}", value)
    for i, name in enumerate(("kCGMouseEventClickState", "kCGMouseEventButtonNumber", "kCGKeyboardEventKeycode",
                              "kCGScrollWheelEventIsContinuous", "kCGScrollWheelEventDeltaAxis1",
                              "kCGScrollWheelEventPointDeltaAxis1", "kCGEventSourceStatePrivate",
                              "kCGEventSourceStateHIDSystemState", "kCGHIDEventTap", "kCGScrollEventUnitLine",
                              "kCGEventTapDisabledByTimeout", "kCGEventTapDisabledByUserInput",
                              "kCGEventSourceStateCombinedSessionState"), 200):
        setattr(q, name, i)
    q.kCGMouseButtonLeft, q.kCGMouseButtonRight, q.kCGMouseButtonCenter = 0, 1, 2
    q.kCGWindowListOptionAll, q.kCGWindowListOptionOnScreenOnly = 0, 1
    q.kCGWindowListOptionIncludingWindow, q.kCGWindowListExcludeDesktopElements = 8, 16

    def query(options, number):
        if options & 8:
            return [w for w in world.windows if w["kCGWindowNumber"] == number]
        return [w for w in world.windows if not options & 1 or w.get("kCGWindowIsOnscreen")]

    q.CGWindowListCopyWindowInfo = query
    q.CGEventSourceCreate = lambda state: state
    q.CGEventCreateMouseEvent = lambda src, kind, point, button: Event(kind)
    q.CGEventCreateKeyboardEvent = lambda src, code, down: Event("down" if down else "up", code=code)
    q.CGEventCreateScrollWheelEvent = lambda src, unit, n, steps: Event("scroll", steps=steps)
    q.CGEventSetFlags = lambda e, flags: setattr(e, "flags", flags)
    q.CGEventGetFlags = lambda e: e.flags
    q.CGEventSetLocation = lambda e, point: setattr(e, "point", point)
    q.CGEventGetLocation = lambda e: e.point
    q.CGEventSetIntegerValueField = lambda e, field, value: e.fields.__setitem__(field, value)
    q.CGEventGetIntegerValueField = lambda e, field: e.fields.get(field, 0)
    q.CGEventKeyboardSetUnicodeString = lambda e, n, text: setattr(e, "text", text)
    q.CGEventKeyboardGetUnicodeString = lambda e, n, a, b: (len(e.text), e.text)
    q.CGEventPost = lambda tap, e: world.sent.append((0, e))
    q.CGEventPostToPid = lambda pid, e: world.sent.append((pid, e))

    def ns_event(kind, location, *_rest):
        return SimpleNamespace(CGEvent=lambda: Event(kind, inside=location))

    app = lambda pid: SimpleNamespace(isHidden=lambda: False, activationPolicy=lambda: 1 if pid == 99 else 0,  # noqa: E731,E501
                                      processIdentifier=lambda: pid, activateWithOptions_=lambda _o: None)
    appkit = types.ModuleType("AppKit")
    appkit.NSEvent = SimpleNamespace(
        mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_=ns_event,  # noqa: E501
        doubleClickInterval=lambda: 0.5)
    appkit.NSRunningApplication = SimpleNamespace(runningApplicationWithProcessIdentifier_=app)
    appkit.NSWindow = SimpleNamespace()
    appkit.NSWorkspace = SimpleNamespace(
        sharedWorkspace=lambda: SimpleNamespace(frontmostApplication=lambda: app(world.front)))

    ax = types.ModuleType("ApplicationServices")

    def attribute(element, name, _none):
        if isinstance(element, int):  # an app
            return 0, [w for w in world.windows if w["kCGWindowOwnerPID"] == element and not w["kCGWindowLayer"]]
        b = element["kCGWindowBounds"]
        values = {"AXTitle": element["title"], "AXRole": "AXSheet" if element["kind"] == "AXSheet" else "AXWindow",
                  "AXSubrole": element["kind"], "AXPosition": SimpleNamespace(x=b["X"], y=b["Y"]),
                  "AXSize": SimpleNamespace(width=b["Width"], height=b["Height"]), "AXMinimized": False}
        return (0, values[name]) if name in values else (-1, None)

    def bring(element, name, value):
        if name == "AXFrontmost" and not world.refuse:
            world.front = element
        return 0

    ax.AXIsProcessTrusted = lambda: True
    ax.AXIsProcessTrustedWithOptions = lambda _o: True
    ax.AXUIElementCreateApplication = lambda pid: pid
    ax.AXUIElementCopyAttributeValue = attribute
    ax.AXUIElementSetAttributeValue = bring
    ax.AXUIElementPerformAction = lambda element, name: None
    ax.AXUIElementSetMessagingTimeout = lambda element, seconds: 0
    ax.AXValueGetValue = lambda value, kind, _none: (True, value)
    ax.kAXTrustedCheckOptionPrompt, ax.kAXValueCGPointType, ax.kAXValueCGSizeType = "prompt", 1, 2
    objc = types.ModuleType("objc")
    objc.autorelease_pool = contextlib.nullcontext
    for name, module in {"Quartz": q, "AppKit": appkit, "ApplicationServices": ax, "objc": objc}.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "src.mac_backend", raising=False)
    # Registers the current attribute, so both it and sys.modules are put back afterwards
    monkeypatch.setattr(sys.modules["src"], "mac_backend", None, raising=False)
    module = importlib.import_module("src.mac_backend")
    world.api = module
    yield world
    sys.modules.pop("src.mac_backend", None)


def test_windows_are_listed_with_titles_and_without_helpers(mac) -> None:
    mac.add(1, 10, "Notes", "My note")
    mac.add(2, 99, "Agent", "No Dock icon")
    mac.add(3, 10, "Notes", "tiny", bounds=(0, 0, 10, 10))
    mac.add(4, 10, "Notes", layer=25)
    mac.add(5, 11, "Safari", "", on=False, bounds=(5, 5, 300, 300))
    mac.add(6, 11, "Safari", "Other Space", on=False, bounds=(9, 9, 300, 300))
    mac.add(7, 12, "Ghost", "own")
    assert [(t.hwnd, t.title) for t in mac.api.list_visible_windows(exclude_pid=12)] == [(1, "My note"),
                                                                                       (6, "Other Space")]


def test_menus_and_dialogs_belong_to_the_target(mac) -> None:
    api = mac.api
    menu = mac.add(3, 10, "Notes", layer=101, bounds=(0, 0, 80, 90))
    sheet = mac.add(4, 10, "Notes", "Save", bounds=(10, 10, 120, 60), kind="AXSheet")
    main, second = mac.add(1, 10, "Notes", "A"), mac.add(2, 10, "Notes", "B", bounds=(50, 50, 200, 100))
    other = mac.add(5, 11, "Safari", "C", layer=101)
    target = api.get_window_target(main)
    assert [api.is_window_matching_target(h, target) for h in (main, menu, sheet, second, other)] == [
        True, True, True, False, False]
    recorded = api.get_window_target(sheet)
    assert recorded.popup and not target.popup
    recorded.hwnd = 1234  # opened again since
    assert api.find_popup(recorded, main) == sheet
    recorded.title = "Save as"
    assert api.find_popup(recorded, main) == 0 and api.find_popup(recorded, main, loose=True) == sheet


def test_saved_window_is_found_again_but_not_confused_with_another_app(mac) -> None:
    mac.add(1, 10, "Safari", "Bank")
    mac.add(2, 11, "Notes", "Ideas")
    saved = WindowTarget(hwnd=1, title="Ideas", process_name="Notes", pid=77)
    assert mac.api.resolve_target_hwnd(saved) == 2
    assert mac.api.resolve_target_hwnd(WindowTarget(hwnd=9, process_name="Gone")) == 0


def test_background_click_goes_to_the_window_only(mac) -> None:
    mac.add(1, 10, "Notes", "A", bounds=(100, 50, 200, 100))
    backend = mac.api.MacBackend()
    assert backend.send_background_mouse_button(1, 20, 30, "left", True)
    assert backend.send_background_mouse_button(1, 60, 30, "left", False)
    assert [(pid, e.kind, e.point) for pid, e in mac.sent] == [
        (10, 5, (120, 80)), (10, 1, (120, 80)), (10, 6, (160, 80)), (10, 2, (160, 80))]  # move, press, drag, release
    press = mac.sent[1][1]
    assert press.fields["inside"] == (20, 70) and press.fields[91] == press.fields[92] == 1
    assert not backend.send_background_mouse_button(404, 1, 1, "left", True)


def test_two_quick_clicks_are_a_double_click(mac) -> None:
    backend, state = mac.api.MacBackend(), sys.modules["Quartz"].kCGMouseEventClickState
    for x in (10, 11, 90):
        backend.send_foreground_mouse_button(x, 10, "left", True)
        backend.send_foreground_mouse_button(x, 10, "left", False)
    assert [e.fields[state] for _p, e in mac.sent if e.kind == 1] == [1, 2, 1]
    assert all(pid == 0 for pid, _e in mac.sent)


def test_combo_carries_its_modifiers_and_lets_go(mac) -> None:
    mac.add(1, 10, "Notes", "A")
    backend, api = mac.api.MacBackend(), mac.api
    backend.send_background_key(1, CMD, down=True)
    backend.send_background_key(1, 0x43, down=True, char="c")
    backend.send_background_key(1, 0x43, down=False, char="c")
    backend.send_background_key(1, CMD, down=False)
    backend.send_background_key(1, 0x41, down=True, char="a")
    assert [(e.fields["code"], e.flags, e.text) for _p, e in mac.sent] == [
        (55, api.FLAG_COMMAND, ""), (8, api.FLAG_COMMAND, ""), (8, api.FLAG_COMMAND, ""), (55, 0, ""), (0, 0, "a")]
    backend.send_background_key(1, SHIFT, down=True)
    mac.windows.clear()  # closed with Shift down
    mac.add(2, 10, "Notes", "B")
    backend.send_background_key(2, 0x42, down=True, char="b")
    assert mac.sent[-1][1].flags == 0
    assert backend.send_foreground_key(0, char="é") and mac.sent[-1][1].text == "é"
    assert not backend.send_foreground_key(0x91)


def test_activate_window_reports_when_macos_refuses(mac) -> None:
    mac.add(2, 11, "Safari", "front")
    mac.add(1, 10, "Notes", "A")
    mac.front = 11
    backend = mac.api.MacBackend()
    assert backend.activate_window(1) and mac.front == 10
    mac.front, mac.refuse = 11, True
    assert backend.activate_window(1) is False
    assert not backend.activate_window(404)


def test_listener_reports_keys_clicks_and_trackpad_scrolling(mac) -> None:
    q, seen = sys.modules["Quartz"], []
    listener = mac.api.InputListener(
        on_move=lambda *a: seen.append(("move", *a)), on_click=lambda x, y, b, d: seen.append((b.name, d)),
        on_scroll=lambda x, y, dx, dy: seen.append(("scroll", dy)), on_press=lambda k: seen.append(("press", k)),
        on_release=lambda k: seen.append(("release", k)))

    def key(kind, code, flags=0, text=""):
        e = Event(kind)
        e.fields[q.kCGKeyboardEventKeycode], e.flags, e.text = code, flags, text
        listener.handle(kind, e)

    key(12, 59, mac.api.FLAG_CONTROL | 0x1)
    key(10, 8, text="\x03")
    key(11, 8, text="\x03")
    key(12, 59)
    key(12, 57, 0x10000)  # Caps Lock
    assert [(what, getattr(k, "value", k).vk) for what, k in seen] == [
        ("press", CTRL), ("press", 0x43), ("release", 0x43), ("release", CTRL)]
    seen.clear()
    listener.handle(25, Event(25))
    listener.handle(26, Event(26))
    for points in (4, 4, 4, -9, -9):
        listener.handle(22, _scroll(q, points))
    assert seen == [("middle", True), ("middle", False), ("scroll", 1), ("scroll", -1)]


def _scroll(q, points):
    e = Event(22)
    e.fields.update({q.kCGScrollWheelEventIsContinuous: 1, q.kCGScrollWheelEventPointDeltaAxis1: points})
    return e
