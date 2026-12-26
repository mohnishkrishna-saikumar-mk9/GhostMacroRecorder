"""Mac key codes <-> the key codes used in macros.

Macros store Windows virtual-key codes on both systems, so the steps list, the hotkeys and the saved
files work the same way everywhere. Only this table knows the Mac's own codes. It has no Mac-only
imports, so it can be tested on any system.

Mac key codes name a place on the keyboard (US layout), not a letter.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# Mac key code -> Windows key code
TO_VK: dict[int, int] = {
    # letters
    0: 0x41, 11: 0x42, 8: 0x43, 2: 0x44, 14: 0x45, 3: 0x46, 5: 0x47, 4: 0x48, 34: 0x49, 38: 0x4A, 40: 0x4B,
    37: 0x4C, 46: 0x4D, 45: 0x4E, 31: 0x4F, 35: 0x50, 12: 0x51, 15: 0x52, 1: 0x53, 17: 0x54, 32: 0x55, 9: 0x56,
    13: 0x57, 7: 0x58, 16: 0x59, 6: 0x5A,
    # digits
    29: 0x30, 18: 0x31, 19: 0x32, 20: 0x33, 21: 0x34, 23: 0x35, 22: 0x36, 26: 0x37, 28: 0x38, 25: 0x39,
    # punctuation
    24: 0xBB, 27: 0xBD, 33: 0xDB, 30: 0xDD, 39: 0xDE, 41: 0xBA, 42: 0xDC, 43: 0xBC, 44: 0xBF, 47: 0xBE, 50: 0xC0,
    10: 0xE2,
    # editing and moving around
    36: 0x0D, 48: 0x09, 49: 0x20, 51: 0x08, 53: 0x1B, 114: 0x2D, 115: 0x24, 116: 0x21, 117: 0x2E, 119: 0x23,
    121: 0x22, 123: 0x25, 124: 0x27, 125: 0x28, 126: 0x26,
    # function keys
    122: 0x70, 120: 0x71, 99: 0x72, 118: 0x73, 96: 0x74, 97: 0x75, 98: 0x76, 100: 0x77, 101: 0x78, 109: 0x79,
    103: 0x7A, 111: 0x7B, 105: 0x7C, 107: 0x7D, 113: 0x7E, 106: 0x7F, 64: 0x80, 79: 0x81, 80: 0x82, 90: 0x83,
    # number pad
    82: 0x60, 83: 0x61, 84: 0x62, 85: 0x63, 86: 0x64, 87: 0x65, 88: 0x66, 89: 0x67, 91: 0x68, 92: 0x69,
    65: 0x6E, 67: 0x6A, 69: 0x6B, 75: 0x6F, 78: 0x6D, 71: 0x0C, 81: 0x92, 76: 0x0D,
    # modifiers: Command takes the place of the Windows key, Option the place of Alt
    59: 0xA2, 62: 0xA3, 58: 0xA4, 61: 0xA5, 56: 0xA0, 60: 0xA1, 55: 0x5B, 54: 0x5C,
}
FROM_VK: dict[int, int] = {vk: code for code, vk in TO_VK.items()}
FROM_VK.update({0x0D: 36, 0x11: 59, 0x12: 58, 0x10: 56})  # the main Return key; modifiers without a side

FLAG_SHIFT, FLAG_CONTROL, FLAG_OPTION, FLAG_COMMAND = 0x20000, 0x40000, 0x80000, 0x100000
MODIFIER_FLAG = {
    0xA0: FLAG_SHIFT, 0xA1: FLAG_SHIFT, 0x10: FLAG_SHIFT,
    0xA2: FLAG_CONTROL, 0xA3: FLAG_CONTROL, 0x11: FLAG_CONTROL,
    0xA4: FLAG_OPTION, 0xA5: FLAG_OPTION, 0x12: FLAG_OPTION,
    0x5B: FLAG_COMMAND, 0x5C: FLAG_COMMAND,
}
# Which of the two keys is down (left or right) is in these extra bits of the event's flags
SIDE_FLAG = {59: 0x1, 56: 0x2, 60: 0x4, 55: 0x8, 54: 0x10, 58: 0x20, 61: 0x40, 62: 0x2000}


@dataclass(frozen=True)
class KeyCode:
    """An ordinary key: its code and the character it typed, if any."""

    vk: int = 0
    char: str = ""

    @classmethod
    def from_char(cls, char: str) -> "KeyCode":
        return cls(char=char)

    @classmethod
    def from_vk(cls, vk: int) -> "KeyCode":
        return cls(vk)


# Same names as on Windows, so steps and saved macros read the same
_NAMED = {
    "enter": 0x0D, "tab": 0x09, "space": 0x20, "backspace": 0x08, "esc": 0x1B, "insert": 0x2D, "delete": 0x2E,
    "home": 0x24, "end": 0x23, "page_up": 0x21, "page_down": 0x22, "left": 0x25, "right": 0x27, "up": 0x26,
    "down": 0x28, "ctrl_l": 0xA2, "ctrl_r": 0xA3, "alt_l": 0xA4, "alt_r": 0xA5, "shift": 0xA0, "shift_r": 0xA1,
    "cmd": 0x5B, "cmd_r": 0x5C, **{f"f{i}": 0x6F + i for i in range(1, 21)},
}
Key = Enum("Key", {name: KeyCode(vk) for name, vk in _NAMED.items()})
Key.__doc__ = "A key with a name instead of a character."
_KEY_BY_VK = {key.value.vk: key for key in Key}


class Button(Enum):
    left = 0
    right = 1
    middle = 2


def key_from_event(keycode: int, text: str) -> "Key | KeyCode | None":
    """The key for a Mac key code and the text it typed. None for keys macros can't use (Fn, Caps Lock)."""
    vk = TO_VK.get(keycode, 0)
    if vk in _KEY_BY_VK:
        return _KEY_BY_VK[vk]
    # Control codes and the private characters macOS uses for arrows and F-keys aren't text
    char = text if len(text) == 1 and ord(text) >= 32 and ord(text) != 127 and not 0xF700 <= ord(text) <= 0xF8FF else ""
    return KeyCode(vk, char) if vk or char else None


def modifier_is_down(keycode: int, flags: int, was_down: bool) -> bool:
    """Whether a modifier key went down or up, from the flags of its event."""
    sides = sum(SIDE_FLAG.values())
    if flags & sides:
        return bool(flags & SIDE_FLAG[keycode])
    if not flags & MODIFIER_FLAG[TO_VK[keycode]]:
        return False
    return not was_down  # made by another program that doesn't say which side
