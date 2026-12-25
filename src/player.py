"""Background and foreground macro playback engine."""

from __future__ import annotations

from dataclasses import replace
import random
import threading
import time
from typing import Callable, Optional

from src.models import MODIFIER_KIND, AppSettings, Macro, MacroEvent, WindowTarget
from src.win32_backend import (
    MK_LBUTTON,
    MK_MBUTTON,
    MK_RBUTTON,
    Win32Backend,
    client_to_screen,
    get_client_size,
    resolve_target_hwnd,
    window_exists,
)

EXTENDED_MODIFIERS = {0xA3, 0xA5, 0x5B, 0x5C}  # right Ctrl, right Alt, both Windows keys
BUTTON_MASK = {"left": MK_LBUTTON, "right": MK_RBUTTON, "middle": MK_MBUTTON}


class _TargetMissing(Exception):
    """The window a step belongs to isn't open."""


class _HeldInput:
    """What the macro is holding down right now, so combos stay together and nothing is left stuck."""

    def __init__(self) -> None:
        self.keys: dict[int, tuple[MacroEvent, int]] = {}  # vk -> (press, window)
        self.buttons: dict[str, tuple[MacroEvent, int]] = {}
        self.added: dict[int, list[int]] = {}  # key -> modifiers we pressed for it ourselves

    def holds(self, kind: str) -> bool:
        return any(MODIFIER_KIND.get(vk) == kind for vk in self.keys)

    def update(self, ev: MacroEvent, hwnd: int) -> None:
        if ev.event_type == "key_down":
            self.keys.setdefault(ev.vk_code, (ev, hwnd))
        elif ev.event_type == "key_up":
            self.keys.pop(ev.vk_code, None)
        elif ev.event_type == "mouse_down":
            self.buttons[(ev.button or "left").lower()] = (ev, hwnd)
        elif ev.event_type == "mouse_up":
            self.buttons.pop((ev.button or "left").lower(), None)

    @property
    def buttons_mask(self) -> int:
        mask = 0
        for name in self.buttons:
            mask |= BUTTON_MASK.get(name, 0)
        return mask


class MacroPlayer:
    """Replays recorded MacroEvents into target windows in the background or foreground."""

    def __init__(
        self,
        backend: Optional[Win32Backend] = None,
        resolve_hwnd_fn: Callable[[Optional[WindowTarget]], int] = resolve_target_hwnd,
        get_client_size_fn: Callable[[int], tuple[int, int]] = get_client_size,
        client_to_screen_fn: Callable[[int, int, int], tuple[int, int]] = client_to_screen,
        on_progress: Optional[Callable[[int, int, int, int], None]] = None,
        on_state_change: Optional[Callable[[bool, str], None]] = None,
        window_exists_fn: Optional[Callable[[int], bool]] = None,
    ) -> None:
        self.backend = backend or Win32Backend()
        self._resolve_hwnd = resolve_hwnd_fn
        self._get_client_size = get_client_size_fn
        self._client_to_screen = client_to_screen_fn
        if window_exists_fn is None:  # made-up handles from a custom resolver can't be checked
            window_exists_fn = window_exists if resolve_hwnd_fn is resolve_target_hwnd else lambda _h: True
        self._window_exists = window_exists_fn
        self._last_point = (0, 0)  # where the real mouse was last sent
        self.on_progress = on_progress
        self.on_state_change = on_state_change

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._playing = False

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    def start(
        self,
        macro: Macro,
        settings: AppSettings,
        override_target: Optional[WindowTarget] = None,
    ) -> bool:
        """Start asynchronous macro playback. Returns False if macro is empty or already playing."""
        if not macro.events:
            if self.on_state_change:
                self.on_state_change(False, "No recorded events to play.")
            return False

        with self._lock:
            if self._playing:
                return False
            self._stop_event.clear()
            self._playing = True

        self._thread = threading.Thread(
            target=self._run_loop,
            args=(macro, settings, override_target),
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        """Request immediate playback stop."""
        self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.0)

    def _resolve_event_hwnd(
        self,
        ev: MacroEvent,
        default_target: Optional[WindowTarget],
        override_target: Optional[WindowTarget],
        hwnd_cache: dict[tuple[int, str, str], tuple[int, float]],
    ) -> tuple[int, Optional[WindowTarget]]:
        """Return (window, target). (0, target) means the target isn't open right now."""
        target = override_target or ev.target or default_target
        if not target:
            return 0, None
        key = (target.hwnd, target.process_name, target.title)
        hwnd, looked_at = hwnd_cache.get(key, (0, float("-inf")))
        if hwnd and self._window_exists(hwnd):
            return hwnd, target
        now = time.monotonic()
        if hwnd or now - looked_at > 1.0:  # searching every window is slow: once a second at most
            hwnd = self._resolve_hwnd(target)
            hwnd_cache[key] = (hwnd, now)
        return hwnd, target

    def _run_loop(
        self,
        macro: Macro,
        settings: AppSettings,
        override_target: Optional[WindowTarget],
    ) -> None:
        mode_label = "Background" if settings.playback_mode == "background" else "Foreground"
        if self.on_state_change:
            self.on_state_change(True, f"Playing ({mode_label})...")

        timed = settings.run_limit_mode == "time"
        # A timed run loops until the clock runs out, so the loop count is open-ended.
        total_loops = 0 if timed else settings.repeat_count  # 0 means infinite
        deadline = time.monotonic() + max(1.0, float(settings.run_duration)) if timed else None
        loop_idx = 0
        events = list(macro.events)
        total_events = len(events)
        speed = max(0.05, float(settings.speed))
        humanize = max(0.0, min(0.5, float(getattr(settings, "humanize_pct", 0)) / 100.0))
        status_msg = "Playback complete."
        skipped, missing_app = 0, ""

        held = _HeldInput()
        last_click_by_hwnd: dict[int, tuple[int, int]] = {}
        try:
            while not self._stop_event.is_set():
                loop_idx += 1
                if total_loops > 0 and loop_idx > total_loops:
                    break

                hwnd_cache: dict[tuple[int, str, str], tuple[int, float]] = {}
                last_click_by_hwnd = {}
                held = _HeldInput()
                prev_ts = events[0].timestamp

                for idx, ev in enumerate(events):
                    if self._stop_event.is_set():
                        break

                    delta = max(0.0, ev.timestamp - prev_ts) / speed
                    if humanize > 0 and delta > 0:
                        # Small random variation so replays don't run at robot-perfect intervals
                        delta *= random.uniform(1.0 - humanize, 1.0 + humanize)
                    prev_ts = ev.timestamp
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= delta:
                            # Not enough time left for this step: wait out the clock and finish.
                            if remaining > 0:
                                self._stop_event.wait(timeout=remaining)
                            break
                    if delta > 0 and self._stop_event.wait(timeout=delta):
                        break

                    if not self._release_in_closed_window(ev, settings, held):
                        hwnd, target = self._resolve_event_hwnd(
                            ev, macro.default_target, override_target, hwnd_cache
                        )
                        if hwnd or target is None:
                            self._play_event(ev, hwnd, settings, last_click_by_hwnd, held)
                        elif ev.event_type in ("mouse_down", "mouse_scroll", "key_down"):
                            missing_app = target.process_name or target.title or "the target window"
                            if settings.playback_mode != "background":
                                # Real clicks and keys would land in whatever window is there instead
                                raise _TargetMissing(f"Stopped: {missing_app} isn't open. Open it and play again.")
                            skipped += 1

                    if self.on_progress:
                        self.on_progress(loop_idx, total_loops, idx + 1, total_events)

                self._release_all(settings, last_click_by_hwnd, held)

                if self._stop_event.is_set():
                    status_msg = "Playback stopped."
                    break

                if deadline is not None and time.monotonic() >= deadline - 1e-3:
                    status_msg = f"Time limit reached after {loop_idx} loop(s)."
                    break

                if total_loops == 0 or loop_idx < total_loops:
                    gap = settings.loop_delay
                    if deadline is not None:
                        gap = min(gap, max(0.0, deadline - time.monotonic()))
                    if gap > 0 and self._stop_event.wait(timeout=gap):
                        status_msg = "Playback stopped."
                        break
            if self._stop_event.is_set():
                status_msg = "Playback stopped."
            elif skipped:
                status_msg = (f"{status_msg.rstrip('.')} — but {missing_app} wasn't open, "
                              f"so {skipped:,} action{'s were' if skipped != 1 else ' was'} skipped.")
        except _TargetMissing as exc:
            status_msg = str(exc)
        except Exception as exc:
            status_msg = f"Playback error: {exc}"
        finally:
            self._release_all(settings, last_click_by_hwnd, held)
            with self._lock:
                self._playing = False
            if self.on_state_change:
                self.on_state_change(False, status_msg)

    def _release_in_closed_window(self, ev: MacroEvent, settings: AppSettings, held: _HeldInput) -> bool:
        """Handle a release whose press went to a window that has closed since (e.g. a menu)."""
        if ev.event_type == "mouse_up":
            press = held.buttons.get((ev.button or "left").lower())
        elif ev.event_type == "key_up":
            press = held.keys.get(ev.vk_code)
        else:
            return False
        if press is None or not press[1] or self._window_exists(press[1]):
            return False
        if settings.playback_mode == "background":
            held.update(ev, 0)  # the window took its state with it
        else:
            self._play_event(self._at_last_point(ev), 0, settings, {}, held)
        return True

    def _at_last_point(self, ev: MacroEvent) -> MacroEvent:
        """The same event at the spot the mouse is already at, for use without a window."""
        return replace(ev, screen_x=self._last_point[0], screen_y=self._last_point[1])

    def _play_event(
        self,
        ev: MacroEvent,
        hwnd: int,
        settings: AppSettings,
        last_click_by_hwnd: dict[int, tuple[int, int]],
        held: _HeldInput,
    ) -> None:
        """Send one event, making sure a combo's modifiers are down before its key."""

        def send(event: MacroEvent, window: int) -> None:
            held.update(event, window)
            self._dispatch_event(
                ev=event,
                hwnd=window,
                settings=settings,
                last_click_by_hwnd=last_click_by_hwnd,
                ctrl_held=held.holds("Ctrl"),
                alt_held=held.holds("Alt"),
                shift_held=held.holds("Shift"),
                buttons_mask=held.buttons_mask,
            )

        if ev.event_type == "key_down" and ev.vk_code in MODIFIER_KIND:
            for added in held.added.values():  # the macro holds this modifier itself from here on
                if ev.vk_code in added:
                    added.remove(ev.vk_code)
        elif ev.event_type == "key_down" and ev.vk_code not in held.keys:
            missing = [vk for vk in ev.modifiers if not held.holds(MODIFIER_KIND[vk])]
            for vk in missing:
                send(MacroEvent(timestamp=ev.timestamp, event_type="key_down", target=ev.target, vk_code=vk,
                                is_extended=vk in EXTENDED_MODIFIERS), hwnd)
            if missing:
                held.added[ev.vk_code] = missing
                if settings.playback_mode != "background":
                    time.sleep(0.015)  # about one game frame, so the modifier is seen first
        send(ev, hwnd)
        if ev.event_type == "key_up":
            for vk in reversed(held.added.pop(ev.vk_code, [])):
                needed = any(vk in down.modifiers for down, _w in held.keys.values())
                if vk in held.keys and not needed:
                    down, window = held.keys[vk]
                    send(replace(down, event_type="key_up"), window)
                elif needed:  # hand it to a key that is still down
                    other = next(k for k, (down, _w) in held.keys.items() if vk in down.modifiers)
                    held.added.setdefault(other, []).append(vk)

    def _release_all(
        self,
        settings: AppSettings,
        last_click_by_hwnd: dict[int, tuple[int, int]],
        held: _HeldInput,
    ) -> None:
        """Let go of everything still held, so Stop never leaves Ctrl or a mouse button stuck."""
        foreground = settings.playback_mode != "background"
        ups = []
        for ev, hwnd in held.buttons.values():
            up = replace(ev, event_type="mouse_up")
            gone = foreground and hwnd and not self._window_exists(hwnd)
            ups.append((self._at_last_point(up), 0) if gone else (up, hwnd))
        # Real key releases need no window: don't pull the target to the front just for them
        ups += [(replace(ev, event_type="key_up"), 0 if foreground else hwnd)
                for ev, hwnd in reversed(list(held.keys.values()))]
        held.added.clear()
        for ev, hwnd in ups:
            held.update(ev, hwnd)
            try:
                self._dispatch_event(ev, hwnd, settings, last_click_by_hwnd, held.holds("Ctrl"),
                                     held.holds("Alt"), held.holds("Shift"), held.buttons_mask)
            except Exception:
                pass  # keep releasing the rest

    def _dispatch_event(
        self,
        ev: MacroEvent,
        hwnd: int,
        settings: AppSettings,
        last_click_by_hwnd: dict[int, tuple[int, int]],
        ctrl_held: bool,
        alt_held: bool,
        shift_held: bool = False,
        buttons_mask: int = 0,
    ) -> None:
        cw, ch = self._get_client_size(hwnd) if hwnd else (0, 0)
        cx, cy = ev.resolve_client_coords(cw, ch, scale=settings.scale_coordinates)

        if settings.playback_mode == "background":
            if not hwnd:
                return
            if ev.event_type == "mouse_move":
                self.backend.send_background_mouse_move(hwnd, cx, cy, buttons_mask=buttons_mask)
            elif ev.event_type in ("mouse_down", "mouse_up"):
                is_down = ev.event_type == "mouse_down"
                if is_down:
                    last_click_by_hwnd[hwnd] = (cx, cy)
                self.backend.send_background_mouse_button(hwnd, cx, cy, ev.button or "left", is_down)
            elif ev.event_type == "mouse_scroll":
                self.backend.send_background_mouse_scroll(hwnd, cx, cy, ev.scroll_dy)
            elif ev.event_type in ("key_down", "key_up"):
                self.backend.send_background_key(
                    hwnd,
                    vk_code=ev.vk_code,
                    scan_code=ev.scan_code,
                    is_extended=ev.is_extended,
                    down=(ev.event_type == "key_down"),
                    char=ev.char,
                    last_click_client=last_click_by_hwnd.get(hwnd),
                    ctrl_held=ctrl_held,
                    alt_held=alt_held,
                    shift_held=shift_held,
                )
            return

        # Foreground fallback (SendInput)
        if hwnd:
            self.backend.activate_window(hwnd)
            sx, sy = self._client_to_screen(hwnd, cx, cy)
        else:
            sx, sy = ev.screen_x, ev.screen_y
        if ev.event_type.startswith("mouse"):
            self._last_point = (sx, sy)

        if ev.event_type == "mouse_move":
            self.backend.send_foreground_mouse_move(sx, sy)
        elif ev.event_type in ("mouse_down", "mouse_up"):
            self.backend.send_foreground_mouse_button(
                sx, sy, ev.button or "left", down=(ev.event_type == "mouse_down")
            )
        elif ev.event_type == "mouse_scroll":
            self.backend.send_foreground_mouse_scroll(sx, sy, ev.scroll_dy)
        elif ev.event_type in ("key_down", "key_up"):
            self.backend.send_foreground_key(
                vk_code=ev.vk_code,
                scan_code=ev.scan_code,
                is_extended=ev.is_extended,
                down=(ev.event_type == "key_down"),
                char=ev.char,
            )

