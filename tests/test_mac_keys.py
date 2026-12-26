"""The Mac key table. It has no Mac-only imports, so it runs everywhere."""

import pytest

from src.hotkeys import SPECIAL_VK_MAP
from src.mac_keys import (FLAG_COMMAND, FLAG_SHIFT, FROM_VK, MODIFIER_FLAG, SIDE_FLAG, TO_VK, Key, KeyCode,
                          key_from_event, modifier_is_down)
from src.models import MODIFIER_KIND


def test_table_covers_the_keyboard_and_survives_the_round_trip() -> None:
    assert len(set(TO_VK)) == len(TO_VK)
    for vk in (*range(0x41, 0x5B), *range(0x30, 0x3A), *range(0x60, 0x6A), *range(0x70, 0x84)):
        assert TO_VK[FROM_VK[vk]] == vk
    assert FROM_VK[0x0D] == 36  # Return, not the Enter of the number pad
    assert set(MODIFIER_FLAG) == set(MODIFIER_KIND)
    assert {TO_VK[code] for code in SIDE_FLAG} <= set(MODIFIER_KIND)
    missing = {name for name, vk in SPECIAL_VK_MAP.items() if vk not in FROM_VK}
    assert missing == {"PAUSE", "SCROLLLOCK", "F21", "F22", "F23", "F24"}  # a Mac has no such keys


def test_names_match_the_ones_windows_records() -> None:
    keyboard = pytest.importorskip("pynput").keyboard
    for key in Key:
        assert getattr(keyboard.Key, key.name).value.vk == key.value.vk, key.name


def test_key_from_event() -> None:
    assert key_from_event(8, "c") == KeyCode(0x43, "c")
    assert key_from_event(8, "\x03") == KeyCode(0x43, "")  # Ctrl+C
    assert key_from_event(123, "\uf702") is Key.left
    assert key_from_event(200, "é") == KeyCode(0, "é")
    assert key_from_event(63, "") is None  # Fn


def test_modifier_sides() -> None:
    left, right = 56, 60
    assert modifier_is_down(left, FLAG_SHIFT | 0x2, False)
    assert not modifier_is_down(left, FLAG_SHIFT | 0x4, True)  # left let go while right is still down
    assert modifier_is_down(right, FLAG_SHIFT | 0x4, True)
    assert not modifier_is_down(left, 0, True)
    assert modifier_is_down(55, FLAG_COMMAND, False) and not modifier_is_down(55, FLAG_COMMAND, True)
