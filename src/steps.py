"""Group raw events into the steps people think in: Ctrl down, C down, C up, Ctrl up = "Ctrl + C",
and a mouse button going down and up = one click (or one drag, if the mouse moved in between).

The recorded events are kept as they are (games need the exact press and release times);
only the steps list and its edits work with these groups.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from src.keys import MODIFIER_VK, key_fields, typed_char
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
    if name.startswith("VK_"):  # recorded with Ctrl or Alt held, or by an older version
        name = typed_char(ev.vk_code, False).strip() or name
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


def _moved(ev: MacroEvent, dx: int, dy: int) -> MacroEvent:
    x, y = max(0, ev.rel_x + dx), max(0, ev.rel_y + dy)
    size = (ev.target.client_width, ev.target.client_height) if ev.target else (0, 0)
    return replace(ev, rel_x=x, rel_y=y, norm_x=round(x / size[0], 6) if size[0] > 0 else 0.0,
                   norm_y=round(y / size[1], 6) if size[1] > 0 else 0.0,
                   screen_x=ev.screen_x + x - ev.rel_x, screen_y=ev.screen_y + y - ev.rel_y)


def step_length(events: list[MacroEvent], step: Step) -> float | None:
    """How long the step is held down. None if that can't be changed: another step happens meanwhile."""
    first, last = step.indices[0], step.indices[-1]
    own = set(step.indices)
    if first == last or any(i not in own and events[i].event_type != "mouse_move" for i in range(first, last)):
        return None
    return events[last].timestamp - events[first].timestamp


def set_length(events: list[MacroEvent], step: Step, length: float) -> list[MacroEvent]:
    """The step held for `length` seconds. Everything after it keeps its own pauses."""
    now = step_length(events, step)
    if now is None:
        return list(events)
    first, last = step.indices[0], step.indices[-1]
    start, result = events[first].timestamp, list(events)
    for i in range(first + 1, len(events)):
        t = events[i].timestamp
        if i > last:
            t += length - now
        elif i == last:
            t = start + length
        elif now > 0:
            t = start + (t - start) * length / now
        result[i] = replace(events[i], timestamp=t)
    return result


def set_end(events: list[MacroEvent], step: Step, end: tuple[int, int]) -> list[MacroEvent]:
    """A drag that ends somewhere else. The way there is bent along with it."""
    first, last = step.indices[0], step.indices[-1]
    dx, dy = end[0] - events[last].rel_x, end[1] - events[last].rel_y
    result = list(events)
    for i in range(first + 1, last + 1):
        if i == last or events[i].event_type == "mouse_move":
            share = (i - first) / (last - first)
            result[i] = _moved(events[i], round(dx * share), round(dy * share))
    return result


def step_keys(events: list[MacroEvent], step: Step) -> tuple[int, list[str]]:
    """The key of a key step and the modifiers held with it."""
    vk = step.press.vk
    kinds = set() if vk in MODIFIER_KIND else step.press.kinds
    return vk, [name for name in MODIFIER_NAMES if name in kinds]


def set_keys(events: list[MacroEvent], step: Step, vk: int, modifiers: list[str]) -> list[MacroEvent]:
    """The step pressing other keys, at the same times. Other steps keep theirs, also if they share a Ctrl."""
    press = step.press
    wanted = [name for name in MODIFIER_NAMES if name in modifiers and MODIFIER_KIND.get(vk) != name]
    drop: set[int] = set()
    present: set[str] = set()
    let_go: list[MacroEvent] = []  # modifiers other steps need, but this one no longer
    for hold in press.holds:
        kind = MODIFIER_KIND[hold.vk]
        if kind in wanted:
            present.add(kind)
        elif [id(m) for m in hold.members] == [id(press)] and not _clicked_inside(events, hold, drop):
            drop.update(hold.indices)
        else:
            let_go.append(events[hold.indices[0]])
    recorded = events[press.indices[0]].modifiers
    present |= {MODIFIER_KIND[m] for m in recorded if MODIFIER_KIND.get(m) in wanted}
    extra = [MODIFIER_VK[name] for name in wanted if name not in present]
    fields = key_fields(vk, "Shift" in wanted, plain=not {"Ctrl", "Alt", "Win"} & set(wanted))

    def key(like: MacroEvent, down: bool, code: int) -> MacroEvent:
        return replace(like, event_type="key_down" if down else "key_up", modifiers=[], **key_fields(code, plain=False))

    result: list[MacroEvent] = []
    for i, ev in enumerate(events):
        if i in drop:
            continue
        if i == press.indices[0]:
            result += [key(ev, False, held.vk_code) for held in let_go] + [key(ev, True, code) for code in extra]
        if i in press.indices:
            keep = [m for m in ev.modifiers if MODIFIER_KIND.get(m) in wanted]
            result.append(replace(ev, **fields, modifiers=keep))
        else:
            result.append(ev)
        if i == press.indices[-1]:
            result += [key(ev, False, code) for code in reversed(extra)] + [key(ev, True, h.vk_code) for h in let_go]
    return result


def _clicked_inside(events: list[MacroEvent], hold: _Press, drop: set[int]) -> bool:
    """Ctrl + click still needs its Ctrl."""
    return any(i not in drop and events[i].event_type.startswith(("mouse_down", "mouse_scroll"))
               for i in range(hold.indices[0], hold.indices[-1] + 1))


@dataclass
class Clip:
    """Copied steps: their events from time 0, and the pause that belongs before them."""

    events: list[MacroEvent]
    wait: float
    steps: int


DEFAULT_WAIT = 0.2  # before a copied step that was the first of its macro


def copy_steps(events: list[MacroEvent], chosen: list[Step]) -> Clip:
    """The chosen steps on their own, with the pauses they had before them."""
    owner: dict[int, int] = {}  # event -> which step it belongs to
    for number, step in enumerate(chosen):
        for hold in step.press.holds if step.press else ():  # "V" needs its Ctrl, also if that went down for "C"
            for i in hold.indices:
                owner.setdefault(i, -1)
        indices = range(step.indices[0], step.indices[-1] + 1) if step.mouse else step.indices
        for i in indices:
            if i in step.indices or events[i].event_type == "mouse_move":
                owner[i] = number
    order, t, copied = sorted(owner), 0.0, []
    for a, b in zip([None, *order], order):
        if a is not None:
            same = b == a + 1 or (owner[a] == owner[b] != -1)
            t += events[b].timestamp - events[a if same else b - 1].timestamp
        copied.append(replace(events[b], timestamp=t))
    first = order[0]
    wait = events[first].timestamp - events[first - 1].timestamp if first else DEFAULT_WAIT
    return Clip(copied, max(0.0, wait), len(chosen))


def paste_steps(events: list[MacroEvent], clip: Clip, step: Step | None, above: bool = False) -> tuple[list[MacroEvent], int]:
    """Events with the copied ones after `step` (or above it; None = at the end), and where they went.
    Everything behind them happens later by as much as they take."""
    at = len(events) if step is None else step.indices[0] if above else step.indices[-1] + 1
    # Never in the middle of a drag, or while Ctrl is down for other steps: the pasted keys would change
    held: set[int | str] = set()
    free = [True]
    for ev in events:
        name = ev.button if ev.event_type.startswith("mouse") else ev.vk_code
        if ev.event_type in ("mouse_down", "key_down") and (ev.event_type == "mouse_down" or name in MODIFIER_KIND):
            held.add(name)
        elif ev.event_type.endswith("_up"):
            held.discard(name)
        free.append(not held)
    places = range(at, -1, -1) if above else range(at, len(free))
    at = next((i for i in places if free[i]), at)

    start = events[at - 1].timestamp + clip.wait if at else (events[0].timestamp if events else 0.0)
    pasted = [replace(ev, timestamp=start + ev.timestamp) for ev in clip.events]
    rest = events[at:]
    if rest:
        pause = rest[0].timestamp - events[at - 1].timestamp if at else clip.wait
        shift = pasted[-1].timestamp + pause - rest[0].timestamp
        rest = [replace(ev, timestamp=ev.timestamp + shift) for ev in rest]
    return [*events[:at], *pasted, *rest], at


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
            result[i] = _moved(ev, dx, dy)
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
        if _clicked_inside(events, hold, drop):
            continue
        drop.update(hold.indices)
    return [ev for i, ev in enumerate(events) if i not in drop]


LANE_OF = {"mouse_down": "click", "mouse_up": "click", "key_down": "key", "key_up": "key",
           "mouse_scroll": "scroll", "mouse_move": "move"}


def step_row(step: Step, events: list[MacroEvent]) -> tuple:
    """What the window shows for a step: (time, length, lane, action, details, window)."""
    ev, last = events[step.indices[0]], events[step.indices[-1]]
    if step.combo:
        action = "Key Combo" if " + " in step.combo else "Key Press"
        details = step.combo
    else:
        action, details = ev.summary()
        details = details.replace("Client ", "", 1)
    if ev.event_type == "mouse_scroll":
        details = f"{abs(ev.scroll_dy)} at ({ev.rel_x}, {ev.rel_y})"
    if step.mouse:
        action = action.replace("Down", step.mouse)
        if step.mouse == "Drag":
            details += f" to ({last.rel_x}, {last.rel_y})"
    if step.held >= 0.5:
        details += f"  ·  held {step.held:.1f}s"
    return (round(ev.timestamp, 3), round(last.timestamp - ev.timestamp, 3), LANE_OF.get(ev.event_type, "move"),
            action, details, (ev.target.title or ev.target.process_name) if ev.target else "")


class StepList:
    """The rows of the steps list, kept up to date while recording."""

    def __init__(self) -> None:
        self.set_events([])

    def set_events(self, events: list[MacroEvent]) -> None:
        self.events = list(events)
        self.steps = group_steps(self.events)
        self.rows = [step_row(step, self.events) for step in self.steps]
        self._number_of = [0] * len(self.events)
        for number, step in enumerate(self.steps, start=1):
            for i in step.indices:
                self._number_of[i] = number
        self._reset_tail()

    def _reset_tail(self) -> None:
        # While recording, only the steps since all keys and buttons were last up can still change
        self._tail_event, self._tail_row = len(self.events), len(self.rows)
        self._open: set[int | str] = set()

    def number(self, event_index: int) -> int:
        """Which step an event belongs to (from 1; 0 = none)."""
        return self._number_of[event_index] if 0 <= event_index < len(self._number_of) else 0

    def append(self, ev: MacroEvent) -> int:
        """Add a live event. Returns the first row that may have changed."""
        self.events.append(ev)
        name = ev.button if ev.event_type.startswith("mouse") else ev.vk_code
        if ev.event_type.endswith("_down"):
            self._open.add(name)
        elif ev.event_type.endswith("_up"):
            self._open.discard(name)
        tail, first = self.events[self._tail_event:], self._tail_row
        self.rows[first:] = [step_row(step, tail) for step in group_steps(tail)]
        if not self._open or len(tail) > 2000:
            self._reset_tail()
        return first
