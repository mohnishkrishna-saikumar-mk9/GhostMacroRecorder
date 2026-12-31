"""What Ghost knows about a key from its code alone, for keys chosen in the window instead of recorded."""

from __future__ import annotations

import ctypes
import sys

from src.mac_keys import _NAMED
from src.models import MODIFIER_KIND

# Keys Windows marks as "extended": the arrows and their neighbours, and the right-hand Ctrl and Alt
EXTENDED_VK_CODES = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x6F, 0xA3, 0xA5}
MODIFIER_VK = {"Ctrl": 0xA2, "Alt": 0xA4, "Shift": 0xA0, "Win": 0x5B}
NAMES = {**{vk: name for name, vk in _NAMED.items()}, 0x13: "pause", 0x14: "caps_lock", 0x2C: "print_screen",
         0x5D: "menu", 0x90: "num_lock", 0x91: "scroll_lock", **{0x6F + i: f"f{i}" for i in range(21, 25)}}
# The US keyboard, for systems that can't be asked: code -> (plain, with Shift)
_US = {0x20: "  ", 0xBA: ";:", 0xBB: "=+", 0xBC: ",<", 0xBD: "-_", 0xBE: ".>", 0xBF: "/?", 0xC0: "`~", 0xDB: "[{",
       0xDC: "\\|", 0xDD: "]}", 0xDE: "'\"", 0xE2: "\\|", 0x6A: "**", 0x6B: "++", 0x6D: "--", 0x6E: "..", 0x6F: "//",
       **{0x30 + i: f"{i}{c}" for i, c in enumerate(")!@#$%^&*(")}, **{0x60 + i: f"{i}{i}" for i in range(10)},
       **{vk: chr(vk).lower() + chr(vk) for vk in range(0x41, 0x5B)}}


def typed_char(vk: int, shift: bool) -> str:
    """The character a key types on the keyboard layout in use ("" for keys like F5 or Enter)."""
    if vk not in _US or vk in NAMES and vk != 0x20:
        return ""
    if sys.platform == "win32" and not 0x60 <= vk <= 0x6F:
        user32 = ctypes.WinDLL("user32")
        held = (ctypes.c_ubyte * 256)()
        if shift:
            held[0x10] = held[0xA0] = 0x80
        text = ctypes.create_unicode_buffer(8)
        # 4 = don't disturb the accents the user may be typing
        if user32.ToUnicode(vk, user32.MapVirtualKeyW(vk, 0), held, text, 8, 4) == 1 and ord(text.value or "\0") >= 32:
            return text.value
    return _US[vk][shift]


def key_fields(vk: int, shift: bool = False, plain: bool = True) -> dict:
    """The fields of a key event. `plain` = without Ctrl, Alt or Win, so the key types its character."""
    return {"vk_code": vk, "key_name": NAMES.get(vk) or typed_char(vk, False) or f"VK_{vk}",
            "char": typed_char(vk, shift) if plain else "", "scan_code": 0, "is_extended": vk in EXTENDED_VK_CODES}


def is_key(vk: int) -> bool:
    return vk in NAMES or vk in _US or vk in MODIFIER_KIND
