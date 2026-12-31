"""Data models and JSON persistence for Ghost Macro Recorder."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Optional


ALLOWED_EVENT_TYPES = frozenset(
    {"mouse_down", "mouse_up", "mouse_move", "mouse_scroll", "key_down", "key_up"}
)
ALLOWED_BUTTONS = frozenset({"", "left", "right", "middle"})
IS_MAC = sys.platform == "darwin"
# What the steps list calls them: a Mac has Option and Command in place of Alt and the Windows key
MODIFIER_LABEL = {"Alt": "Option", "Win": "Cmd"} if IS_MAC else {}
# Virtual-key codes of the modifier keys -> the name shown in a combo
MODIFIER_NAMES = ("Ctrl", "Alt", "Shift", "Win")
MODIFIER_KIND = {
    0x11: "Ctrl", 0xA2: "Ctrl", 0xA3: "Ctrl",
    0x12: "Alt", 0xA4: "Alt", 0xA5: "Alt",
    0x10: "Shift", 0xA0: "Shift", 0xA1: "Shift",
    0x5B: "Win", 0x5C: "Win",
}
# Room for hours of recorded mouse movement; these only guard against files that aren't real macros.
# save() checks them too, so anything that can be saved can be opened again.
MAX_MACRO_FILE_BYTES = 256 * 1024 * 1024
MAX_MACRO_EVENTS = 500_000


# In a file, a press and its release are one entry: the release, plus what was different when it went down
PRESS_ENTRIES = {"mouse_click": ("mouse_down", "mouse_up"), "key_press": ("key_down", "key_up")}


def _join_presses(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per click or key press. Unchanged if the events could not be rebuilt exactly."""
    joined: list[dict[str, Any]] = []
    held: dict[tuple, list[int]] = {}
    gone: set[int] = set()
    for i, row in enumerate(rows):
        kind, _, way = row["event_type"].partition("_")
        name = (kind, row["button"] if kind == "mouse" else row["vk_code"])
        if way == "down":
            held.setdefault(name, []).append(i)  # a held key repeats its "down"
        elif way == "up" and name in held:
            downs = held.pop(name)
            gone.update(downs)
            entry = dict(row, event_type="mouse_click" if kind == "mouse" else "key_press")
            entry["pressed"] = [
                {k: v for k, v in {"modifiers": [], **rows[d]}.items()
                 if k != "event_type" and v != row.get(k, [] if k == "modifiers" else None)} for d in downs]
            row = entry
        joined.append(row)
    downs_left = {i for indices in held.values() for i in indices}
    result = [row for i, row in enumerate(joined) if i not in gone or i in downs_left]
    return result if _split_presses(result) == rows else rows


def _split_presses(entries: list[Any]) -> list[Any]:
    """The separate press and release events again, in the order they happened."""
    rows: list[Any] = []
    split = False
    for entry in entries:
        names = PRESS_ENTRIES.get(str(entry.get("event_type", ""))) if isinstance(entry, dict) else None
        if names is None:
            rows.append(entry)
            continue
        pressed = entry.get("pressed")
        if not isinstance(pressed, list) or not pressed or not all(isinstance(p, dict) for p in pressed):
            raise ValueError("A click or key press in this macro doesn't say when it was pressed.")
        split = True
        up = {k: v for k, v in entry.items() if k != "pressed"}
        for changes in pressed:
            row = {**up, **changes, "event_type": names[0]}
            if not row.get("modifiers"):
                row.pop("modifiers", None)
            rows.append(row)
        rows.append({**up, "event_type": names[1]})
    if split:
        rows.sort(key=lambda r: float(r.get("timestamp", 0.0)) if isinstance(r, dict) else 0.0)
    return rows


def _replace_file(path: Path, data: bytes) -> None:
    """Write beside the file, then swap: a full disk or a crash can't destroy the previous version."""
    partial = path.with_name(path.name + ".tmp")
    try:
        partial.write_bytes(data)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


@dataclass
class WindowTarget:
    """Identifies a desktop window so events can be recorded and replayed relative to it."""

    hwnd: int = 0
    title: str = ""
    process_name: str = ""
    class_name: str = ""
    pid: int = 0
    client_width: int = 0
    client_height: int = 0
    popup: bool = False  # a dialog or menu that belongs to another window

    @property
    def display_label(self) -> str:
        """Return a readable window label for dropdowns and timelines."""
        proc = self.process_name or "unknown"
        title = self.title.strip() or self.class_name or f"HWND {self.hwnd}"
        if len(title) > 48:
            title = title[:45] + "..."
        return f"[{proc}] {title}"

    def to_dict(self) -> dict[str, Any]:
        data = dict(vars(self))
        if not self.popup:
            del data["popup"]
        return data

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> Optional[WindowTarget]:
        if not data:
            return None
        return cls(
            hwnd=int(data.get("hwnd", 0)),
            title=str(data.get("title", "")),
            process_name=str(data.get("process_name", "")),
            class_name=str(data.get("class_name", "")),
            pid=int(data.get("pid", 0)),
            client_width=int(data.get("client_width", 0)),
            client_height=int(data.get("client_height", 0)),
            popup=bool(data.get("popup", False)),
        )


@dataclass
class MacroEvent:
    """A single recorded mouse or keyboard event bound to a window target."""

    timestamp: float
    event_type: str  # mouse_down, mouse_up, mouse_move, mouse_scroll, key_down, key_up
    target: Optional[WindowTarget] = None
    rel_x: int = 0
    rel_y: int = 0
    norm_x: float = 0.0
    norm_y: float = 0.0
    screen_x: int = 0
    screen_y: int = 0
    button: str = ""
    scroll_dx: int = 0
    scroll_dy: int = 0
    vk_code: int = 0
    key_name: str = ""
    char: str = ""
    scan_code: int = 0
    is_extended: bool = False
    modifiers: list[int] = field(default_factory=list)  # modifier keys held when this key went down

    def resolve_client_coords(
        self, current_width: int, current_height: int, scale: bool = True
    ) -> tuple[int, int]:
        """Compute target client coordinates, optionally scaling to current window size."""
        if scale and current_width > 0 and current_height > 0 and (self.norm_x or self.norm_y):
            x = int(round(self.norm_x * current_width))
            y = int(round(self.norm_y * current_height))
            return max(0, min(current_width - 1, x)), max(0, min(current_height - 1, y))
        return self.rel_x, self.rel_y

    def summary(self) -> tuple[str, str]:
        """Return (action_label, detail_text) for timeline display."""
        if self.event_type == "mouse_down":
            return f"{self.button.capitalize()} Down", f"Client ({self.rel_x}, {self.rel_y})"
        if self.event_type == "mouse_up":
            return f"{self.button.capitalize()} Up", f"Client ({self.rel_x}, {self.rel_y})"
        if self.event_type == "mouse_move":
            return "Mouse Move", f"Client ({self.rel_x}, {self.rel_y})"
        if self.event_type == "mouse_scroll":
            direction = "Up" if self.scroll_dy > 0 else "Down"
            return f"Scroll {direction}", f"dy={self.scroll_dy} @ ({self.rel_x}, {self.rel_y})"
        if self.event_type == "key_down":
            label = self.key_name or self.char or f"VK_{self.vk_code}"
            return "Key Down", label
        if self.event_type == "key_up":
            label = self.key_name or self.char or f"VK_{self.vk_code}"
            return "Key Up", label
        return self.event_type, ""

    def to_dict(self) -> dict[str, Any]:
        data = dict(vars(self), modifiers=list(self.modifiers))  # asdict() is ten times slower
        data["target"] = self.target.to_dict() if self.target else None
        if not self.modifiers:
            del data["modifiers"]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MacroEvent:
        if not isinstance(data, dict):
            raise ValueError("Macro event entry must be an object.")
        event_type = str(data.get("event_type", ""))
        if event_type not in ALLOWED_EVENT_TYPES:
            raise ValueError(f"Unsupported macro event type: {event_type!r}")
        button = str(data.get("button", "")).lower()
        if button not in ALLOWED_BUTTONS:
            raise ValueError(f"Unsupported mouse button: {button!r}")
        timestamp = max(0.0, float(data.get("timestamp", 0.0)))
        vk_code = max(0, min(0xFF, int(data.get("vk_code", 0))))
        char = str(data.get("char", ""))[:1]
        raw_mods = data.get("modifiers") or []
        if not isinstance(raw_mods, list):
            raise ValueError("Macro event 'modifiers' must be a list.")
        modifiers = [vk for vk in dict.fromkeys(int(m) for m in raw_mods) if vk in MODIFIER_KIND]
        return cls(
            timestamp=timestamp,
            event_type=event_type,
            target=WindowTarget.from_dict(data.get("target")),
            rel_x=int(data.get("rel_x", 0)),
            rel_y=int(data.get("rel_y", 0)),
            norm_x=max(0.0, min(1.0, float(data.get("norm_x", 0.0)))),
            norm_y=max(0.0, min(1.0, float(data.get("norm_y", 0.0)))),
            screen_x=int(data.get("screen_x", 0)),
            screen_y=int(data.get("screen_y", 0)),
            button=button,
            scroll_dx=int(data.get("scroll_dx", 0)),
            scroll_dy=int(data.get("scroll_dy", 0)),
            vk_code=vk_code,
            key_name=str(data.get("key_name", ""))[:32],
            char=char,
            scan_code=max(0, min(0xFF, int(data.get("scan_code", 0)))),
            is_extended=bool(data.get("is_extended", False)),
            modifiers=modifiers,
        )


@dataclass
class Macro:
    """A complete recorded macro with target metadata and ordered events."""

    name: str = "Untitled Macro"
    version: int = 2  # 2: steps know whether they were recorded in a pop-up
    default_target: Optional[WindowTarget] = None
    events: list[MacroEvent] = field(default_factory=list)

    @property
    def duration(self) -> float:
        if not self.events:
            return 0.0
        return max(0.0, self.events[-1].timestamp - self.events[0].timestamp)

    def save(self, path: str | Path) -> Path:
        """Write the macro. Raises ValueError if it is too big to be opened again."""
        target_path = Path(path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if len(self.events) > MAX_MACRO_EVENTS:
            raise ValueError(f"This macro has {len(self.events):,} events; the most a file can hold is "
                             f"{MAX_MACRO_EVENTS:,}. Use Trim moves, or delete some steps, and save again.")
        head = json.dumps({
            "name": self.name,
            "version": self.version,
            "default_target": self.default_target.to_dict() if self.default_target else None,
        })
        # One click, key press or move per line
        rows = _join_presses([ev.to_dict() for ev in self.events])
        lines = ",\n".join(json.dumps(row, separators=(",", ":")) for row in rows)
        data = f'{head[:-1]}, "events": [\n{lines}\n]}}\n'.encode("utf-8")
        if len(data) > MAX_MACRO_FILE_BYTES:
            raise ValueError("This macro is too big to save. Use Trim moves, or delete some steps, and save again.")
        _replace_file(target_path, data)
        return target_path

    @classmethod
    def load(cls, path: str | Path) -> Macro:
        src_path = Path(path)
        if src_path.stat().st_size > MAX_MACRO_FILE_BYTES:
            raise ValueError(f"Macro file exceeds maximum allowed size ({MAX_MACRO_FILE_BYTES // 1024 ** 2} MB).")
        data = json.loads(src_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Macro file root must be a JSON object.")
        raw_events = data.get("events", [])
        if not isinstance(raw_events, list):
            raise ValueError("Macro 'events' field must be a list.")
        raw_events = _split_presses(raw_events)
        if len(raw_events) > MAX_MACRO_EVENTS:
            raise ValueError(f"Macro exceeds maximum event count ({MAX_MACRO_EVENTS}).")
        return cls(
            name=str(data.get("name", src_path.stem))[:120],
            version=int(data.get("version", 1)),
            default_target=WindowTarget.from_dict(data.get("default_target")),
            events=[MacroEvent.from_dict(item) for item in raw_events],
        )


# What a settings file may contain; anything else falls back to the default for that setting
SETTING_CHOICES = {
    "playback_mode": ("background", "foreground"),
    "record_scope": ("target", "all"),
    "run_limit_mode": ("count", "time"),
    "on_finish": ("none", "notify", "sound"),
}
SETTING_RANGES = {
    "speed": (0.25, 5.0), "repeat_count": (0, 10**9), "run_duration": (1.0, 86400.0), "loop_delay": (0.0, 86400.0),
    "start_delay": (0, 60), "humanize_pct": (0, 50), "last_update_check": (0.0, 1e11),
}


def _clean_setting(name: str, value: Any, default: Any) -> Any:
    """Return value if it is usable for this setting (numbers are kept in range), else the default."""
    if isinstance(default, bool) or isinstance(default, str):
        ok = type(value) is type(default) and value in SETTING_CHOICES.get(name, (value,))
        return value if ok else default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    low, high = SETTING_RANGES[name]
    return type(default)(max(low, min(high, value)))


@dataclass
class AppSettings:
    """User-configurable settings persisted locally."""

    playback_mode: str = "background"  # "background" | "foreground"
    record_scope: str = "target"  # "target" | "all"
    record_mouse_moves: bool = False
    scale_coordinates: bool = True
    minimize_on_record: bool = False
    minimize_on_play: bool = False
    close_to_tray: bool = True
    speed: float = 1.0
    repeat_count: int = 1  # 0 = infinite
    run_limit_mode: str = "count"  # "count" (repeat N times) | "time" (loop until duration ends)
    run_duration: float = 60.0  # seconds, used when run_limit_mode == "time"
    loop_delay: float = 0.25
    # On a Mac the F-keys change brightness and volume unless Fn is held
    hotkey_record: str = "CTRL+ALT+R" if IS_MAC else "F9"
    hotkey_play: str = "CTRL+ALT+P" if IS_MAC else "F10"
    hotkey_stop: str = "CTRL+ALT+S" if IS_MAC else "F12"
    hotkey_target: str = "CTRL+ALT+T"  # set the target to whichever window you're in
    start_delay: int = 0  # seconds of countdown before playback starts
    humanize_pct: int = 0  # random +/- variation applied to each wait, in percent
    on_finish: str = "none"  # "none" | "notify" | "sound"
    always_on_top: bool = False
    appearance_mode: str = "Dark"
    check_updates: bool = True  # ask GitHub (about once a day) whether a newer version exists
    last_update_check: float = 0.0  # unix time of the last automatic check
    skipped_version: str = ""  # "Skip this version" was chosen for this one

    def save(self, path: str | Path) -> Path:
        target_path = Path(path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(asdict(self), indent=2).encode("utf-8")
        try:
            _replace_file(target_path, data)
        except PermissionError:  # e.g. antivirus has the file open: write into it instead
            target_path.write_bytes(data)
        return target_path

    @classmethod
    def load(cls, path: str | Path) -> AppSettings:
        """Read the settings. A damaged file never stops the app: whatever is still usable is kept."""
        target_path = Path(path)
        if not target_path.exists():
            return cls()
        try:
            data = json.loads(target_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):  # ValueError: not JSON, or not even text
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls(**{k: _clean_setting(k, data[k], default) for k, default in asdict(cls()).items() if k in data})

