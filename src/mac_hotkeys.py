"""Global hotkeys on macOS, with Carbon's RegisterEventHotKey.

It needs no permission and sees nothing but the registered keys. Everything here runs on the main
thread: that is where macOS delivers hotkeys, through its event loop (see engine.py).
"""

from __future__ import annotations

import ctypes
from typing import Callable

from src.mac_keys import FROM_VK

_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")


def _code(text: str) -> int:
    return int.from_bytes(text.encode("ascii"), "big")


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventType(ctypes.Structure):
    _fields_ = [("event_class", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


_Handler = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)

_carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
_carbon.GetApplicationEventTarget.argtypes = []
_carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, _Handler, ctypes.c_ulong, ctypes.POINTER(_EventType),
                                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_carbon.InstallEventHandler.restype = ctypes.c_int32
_carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _HotKeyID, ctypes.c_void_p,
                                        ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
_carbon.RegisterEventHotKey.restype = ctypes.c_int32
_carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
_carbon.UnregisterEventHotKey.restype = ctypes.c_int32
_carbon.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
_carbon.GetEventParameter.restype = ctypes.c_int32

SIGNATURE = _code("Ghst")
KEYBOARD, HOTKEY_PRESSED = _code("keyb"), 5
DIRECT_OBJECT, HOTKEY_ID_TYPE = _code("----"), _code("hkid")

_refs: dict[int, ctypes.c_void_p] = {}
_callbacks: dict[int, Callable[[], None]] = {}


def _on_event(_next, event, _data) -> int:
    pressed = _HotKeyID()
    _carbon.GetEventParameter(event, DIRECT_OBJECT, HOTKEY_ID_TYPE, None, ctypes.sizeof(pressed), None,
                              ctypes.byref(pressed))
    callback = _callbacks.get(pressed.id)
    if pressed.signature != SIGNATURE or callback is None:
        return -9874  # eventNotHandledErr
    callback()
    return 0


_handler = _Handler(_on_event)  # must stay alive as long as the app
_installed = False


def register(hotkey_id: int, vk: int, modifiers: int, callback: Callable[[], None]) -> bool:
    global _installed
    code = FROM_VK.get(vk)
    if code is None:
        return False
    target = _carbon.GetApplicationEventTarget()
    if not _installed:
        kind = _EventType(KEYBOARD, HOTKEY_PRESSED)
        _installed = _carbon.InstallEventHandler(target, _handler, 1, ctypes.byref(kind), None, None) == 0
    ref = ctypes.c_void_p()
    if _carbon.RegisterEventHotKey(code, modifiers, _HotKeyID(SIGNATURE, hotkey_id), target, 0,
                                   ctypes.byref(ref)) != 0:
        return False
    unregister(hotkey_id)
    _refs[hotkey_id], _callbacks[hotkey_id] = ref, callback
    return _installed


def unregister(hotkey_id: int) -> None:
    ref = _refs.pop(hotkey_id, None)
    _callbacks.pop(hotkey_id, None)
    if ref:
        _carbon.UnregisterEventHotKey(ref)
