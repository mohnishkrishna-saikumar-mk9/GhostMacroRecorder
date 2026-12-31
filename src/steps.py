"""Group raw events into the steps people think in: Ctrl down, C down, C up, Ctrl up = "Ctrl + C",
and a mouse button going down and up = one click (or one drag, if the mouse moved in between).

The recorded events are kept as they are (games need the exact press and release times);
only the steps list, the step counts and Delete work with these groups.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from src.models import MODIFIER_KIND, MODIFIER_LABEL, MODIFIER_NAMES, MacroEvent

# A key that was already down counts as part of a combo only if it overlaps the modifier this
# long. Fast typists overlap keys for a moment ("a" still down when Shift goes down for "B").
MIN_OVERLAP = 0.3
CLICK_SLOP = 3  # pixels the mouse may move during a click before it counts as a drag


@dataclass(eq=False)
class _Press:
    """One key from its first key_down to its key_up, including auto-repeats."""

    vk: int
    start: float
    end: float
    indices: list[int] = field(default_factory=list)
    kinds: set[str] = field(default_factory=set)
    holds: list["_Press"] = field(default_factory=list)  # modifiers held during this key
    members: list["_Press"] = field(default_factory=list)  # keys pressed during this modifier
    already_down: list["_Press"] = field(default_factory=list)


@dataclass(eq=False)
class Step:
    """One row of the steps list."""

    indices: list[int]
    combo: str = ""  # "Ctrl + C", or "Shift" for a modifier pressed on its own
    held: float = 0.0
    press: _Press | None = None
    mouse: str = ""  # "Click" or "Drag" when this is a whole button press


def key_label(ev: MacroEvent) -> str:
    """Name of the key itself: Shift+1 is "1", not "!"."""
    if 0x41 <= ev.vk_code <= 0x5A or 0x30 <= ev.vk_code <= 0x39:
        return chr(ev.vk_code)
    name = ev.key_name or ev.char or f"VK_{ev.vk_code}"
    return name.replace("_", " ").title() if len(name) > 1 else name


def _clicks(events: list[MacroEvent]) -> list[tuple[int, int]]:
    """Each button press with its release, if both happened in the same window."""
    pairs: list[tuple[int, int]] = []
    pressed: dict[str, int] = {}
    for i, ev in enumerate(events):
        if ev.event_type == "mouse_down":
            pressed[ev.button] = i
        elif ev.event_type == "mouse_up" and ev.button in pressed:
            down = pressed.pop(ev.button)
            a, b = events[down].target, ev.target
            if (a.hwnd if a else 0) == (b.hwnd if b else 0):
                pairs.append((down, i))
    return pairs


def group_steps(events: list[MacroEvent]) -> list[Step]:
    open_mods: dict[int, _Press] = {}
    open_keys: dict[int, _Press] = {}
    holds: list[_Press] = []
    presses: list[_Press] = []

    for i, ev in enumerate(events):
        if ev.event_type not in ("key_down", "key_up") or not ev.vk_code:
            continue
        kind = MODIFIER_KIND.get(ev.vk_code)
        group = open_mods if kind else open_keys
        press = group.get(ev.vk_code)
        if press is None:
            if ev.event_type == "key_up":
                continue  # a release on its own stays a plain row
            press = _Press(ev.vk_code, ev.timestamp, ev.timestamp)
            group[ev.vk_code] = press
            if kind:
                press.kinds = {kind}
                press.already_down = list(open_keys.values())
                holds.append(press)
            else:
                press.holds = list(open_mods.values())
                press.kinds = {MODIFIER_KIND[m] for m in (*open_mods, *ev.modifiers) if m in MODIFIER_KIND}
                for hold in press.holds:
                    hold.members.append(press)
                presses.append(press)
        press.indices.append(i)
        press.end = ev.timestamp
        if ev.event_type == "key_up":
            del group[ev.vk_code]

    # Modifier added to a key that was already held (hold W, then Shift to sprint)
    for hold in holds:
        if hold.members:
            continue
        for press in hold.already_down:
            if min(hold.end, press.end) - max(hold.start, press.start) >= MIN_OVERLAP:
                press.kinds |= hold.kinds
                press.holds.append(hold)
                hold.members.append(press)

    steps: list[Step] = []
    used: set[int] = set()

    def add(press: _Press, indices: list[int], label: str) -> None:
        steps.append(Step(sorted(indices), label, press.end - press.start, press))
        used.update(indices)

    for press in presses:
        indices = list(press.indices)
        for hold in press.holds:  # shown with the first key of the hold
            indices += [i for i in hold.indices if i not in used]
        names = [MODIFIER_LABEL.get(name, name) for name in MODIFIER_NAMES if name in press.kinds]
        add(press, indices, " + ".join([*names, key_label(events[press.indices[0]])]))
    for hold in holds:
        if not hold.members:
            kind = next(iter(hold.kinds))
            add(hold, hold.indices, MODIFIER_LABEL.get(kind, kind))
    for down, up in _clicks(events):
        a, b = events[down], events[up]
        moved = max(abs(a.rel_x - b.rel_x), abs(a.rel_y - b.rel_y)) > CLICK_SLOP
        steps.append(Step([down, up], held=b.timestamp - a.timestamp, mouse="Drag" if moved else "Click"))
        used.update((down, up))
    steps += [Step([i]) for i in range(len(events)) if i not in used]
    steps.sort(key=lambda s: s.indices[0])
    return steps


def wait_before(events: list[MacroEvent], step: Step) -> float:
    """Seconds between the previous event and this step (0 for the first one)."""
    first = step.indices[0]
    return max(0.0, events[first].timestamp - events[first - 1].timestamp) if first else 0.0


def edit_step(events: list[MacroEvent], step: Step, wait: float | None = None,
              position: tuple[int, int] | None = None) -> list[MacroEvent]:
    """New events with this step moved in time and/or on screen. Everything after it keeps its own pauses."""
    result = list(events)
    first = step.indices[0]
    if position is not None and events[first].event_type.startswith("mouse"):
        dx, dy = position[0] - events[first].rel_x, position[1] - events[first].rel_y
        path = range(first, step.indices[-1] + 1)  # a drag takes the mouse moves along
        for i in path:
            ev = events[i]
            if dx == dy == 0 or (i not in step.indices and ev.event_type != "mouse_move"):
                continue
            x, y = max(0, ev.rel_x + dx), max(0, ev.rel_y + dy)
            size = (ev.target.client_width, ev.target.client_height) if ev.target else (0, 0)
            result[i] = replace(ev, rel_x=x, rel_y=y,
                                norm_x=round(x / size[0], 6) if size[0] > 0 else 0.0,
                                norm_y=round(y / size[1], 6) if size[1] > 0 else 0.0,
                                screen_x=ev.screen_x + x - ev.rel_x, screen_y=ev.screen_y + y - ev.rel_y)
    if wait is not None and first:
        shift = max(0.0, wait) - wait_before(events, step)
        if abs(shift) > 1e-6:
            result[first:] = [replace(ev, timestamp=ev.timestamp + shift) for ev in result[first:]]
    return result


def remove_steps(events: list[MacroEvent], chosen: list[Step]) -> list[MacroEvent]:
    """Events without the chosen steps. A modifier stays while another step still needs it."""
    drop: set[int] = set()
    gone: set[int] = set()
    holds: dict[int, _Press] = {}
    for step in chosen:
        if step.press is None:
            drop.update(step.indices)
            continue
        drop.update(step.press.indices)
        gone.add(id(step.press))
        holds.update({id(h): h for h in step.press.holds})
    for hold in holds.values():
        if any(id(member) not in gone for member in hold.members):
            continue
        inside = range(hold.indices[0], hold.indices[-1] + 1)
        if any(i not in drop and events[i].event_type.startswith(("mouse_down", "mouse_scroll")) for i in inside):
            continue  # Ctrl + click still needs its Ctrl
        drop.update(hold.indices)
    return [ev for i, ev in enumerate(events) if i not in drop]
