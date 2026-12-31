// The page: shows what the engine reports and sends it what the user does. Everything recorded (window
// titles, names) is put in as text, never as HTML.
"use strict";

const $ = (id) => document.getElementById(id);
const ROW = 40;
const [TIME, LENGTH, LANE, ACTION, DETAILS, WINDOW] = [0, 1, 2, 3, 4, 5];
const LANES = ["click", "key", "scroll", "move"];

let state = null;
let rows = [];
let macros = [];
let playing = { row: -1, time: 0 };
let recordedFrom = 0;
let picked = new Set();
let anchor = -1; // where a Shift selection starts
let cursor = -1; // the row the arrow keys are on
let sideOpen = null; // null = whatever fits
let capturing = "";
let download = 0;

const ask = (cmd, args) => ghost.ask(cmd, args).catch((error) => tell("Something went wrong", clean(error)));
const set = (changes) => ask("set", changes);
const clean = (error) => String(error.message || error).replace(/^Error invoking remote method '\w+': (Error: )?/, "");

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name === "class") node.className = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name in node && typeof value !== "string") node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

/** A moment in the macro: "1.3 s", from a minute on "2:05.3". */
const clock = (s) => {
  const tenths = Math.floor(s * 10 + 1e-6), rest = ((tenths % 600) / 10).toFixed(1);
  return tenths < 600 ? `${rest} s` : `${Math.floor(tenths / 600)}:${rest.padStart(4, "0")}`;
};
/** The big time beside Play: "1.7 sec", "2 min 05 sec" or "1 h 05 min", with small units. */
function bigTime(s) {
  const whole = Math.floor(s + 1e-6), two = (n) => String(n).padStart(2, "0");
  const parts = s < 60 ? [[(Math.floor(s * 10 + 1e-6) / 10).toFixed(1), "sec"]]
    : s < 3600 ? [[Math.floor(whole / 60), "min"], [two(whole % 60), "sec"]]
    : [[Math.floor(whole / 3600), "h"], [two(Math.floor(whole / 60) % 60), "min"]];
  return parts.flatMap(([n, unit]) => [String(n), el("small", {}, unit)]);
}
function drawClock() {
  if (state.recording) return;
  $("clock").replaceChildren(...(state.playing ? [...bigTime(playing.time), el("small", { class: "of" }, "of"), el("span", {}, ...bigTime(state.duration))] : bigTime(state.duration)));
}
const speedText = (v) => `${Number(v.toFixed(2))}×`;

// ------------------------------------------------------------------ what the engine reports
ghost.on((event, data) => {
  if (event === "state") {
    const before = state;
    state = data;
    if (data.recording && !(before && before.recording)) recordedFrom = performance.now();
    if (!data.playing) playing = { row: -1, time: 0 };
    if (!before || before.file !== data.file) drawLibrary();
    drawState();
  } else if (event === "steps") {
    rows.length = data.from;
    for (const row of data.rows) rows.push(row);
    if (data.from === 0) {
      picked = new Set([...picked].filter((i) => i < rows.length));
      if (picked.size > 1 || !keepPicked) picked.clear();
      keepPicked = false;
    }
    drawRows();
    drawCounts();
    if (state && state.recording) $("list").scrollTop = $("list").scrollHeight;
    drawTape();
  } else if (event === "progress") {
    playing = data;
    follow(data.row);
    drawNow();
    drawTape();
  } else if (event === "library") {
    macros = data;
    drawLibrary();
  } else if (event === "download") {
    download = data;
    drawUpdate();
  } else if (event === "confirm") askToSave(data);
  else if (event === "problem") tell(data.title, data.text);
  else if (event === "permission") askPermission(data);
});
let keepPicked = false;

function drawState() {
  const s = state.settings;
  $("name").textContent = state.name;
  $("name").classList.toggle("dirty", state.dirty);
  document.title = `${state.name}${state.dirty ? " •" : ""} — Ghost Macro Recorder`; // for the taskbar
  $("name").title = state.dirty ? "Not saved yet" : state.file;
  const busy = state.recording || state.playing || state.countdown > 0;
  document.body.classList.toggle("recording", state.recording);
  document.body.classList.toggle("playing", state.playing);
  $("undo").disabled = busy || !state.undo;
  $("redo").disabled = busy || !state.redo;
  $("save").disabled = busy || !state.steps;
  $("save").classList.toggle("primary", state.dirty && !busy);
  $("record").disabled = state.playing;
  $("play").disabled = state.recording || (!state.steps && !busy);
  key("record", state.recording, "Record", state.keys.record.label);
  key("play", state.playing || state.countdown > 0, "Play", state.keys.play.label);

  // Only the button for the next move is coloured
  $("record").classList.toggle("main", state.recording || (!state.steps && !busy));
  $("play").classList.toggle("main", !state.recording && (busy || state.steps > 0));

  const t = state.targets;
  $("targetName").textContent = !t.length ? "Every window" : t.length === 1 ? t[0].app.replace(/\.exe$/i, "") : `${t.length} windows`;
  $("targetTitle").textContent = t.map((w) => w.title).join(" · ");
  $("target").disabled = $("pick").disabled = busy;
  const only = t.length > 0 && s.record_scope === "target";
  $("scopeTarget").textContent = t.length > 1 ? "Those windows" : "That window";
  $("scopeTarget").setAttribute("aria-pressed", String(only));
  $("scopeAll").setAttribute("aria-pressed", String(!only));
  $("scopeTarget").disabled = $("scopeAll").disabled = busy;
  $("pick").classList.toggle("on", state.picking > 0);
  $("pick").lastElementChild.textContent = state.picking > 0 ? `Click it… ${state.picking}` : "Pick window";

  $("modeChip").textContent = s.playback_mode === "background" ? "In background" : "Real mouse";
  $("speedChip").textContent = speedText(s.speed);
  $("repeatChip").textContent = s.run_limit_mode === "time" ? `For ${span(s.run_duration)}` : s.repeat_count === 0 ? "Until stopped" : state.runs;
  tool("pathTool", s.record_mouse_moves);
  tool("countTool", s.start_delay > 0, s.start_delay ? `Countdown ${s.start_delay} s` : "Countdown");
  tool("naturalTool", s.humanize_pct > 0, s.humanize_pct ? `Natural: ${s.humanize_pct > 5 ? "strong" : "light"}` : "Natural timing");
  tool("hideTool", s.minimize_on_record || s.minimize_on_play);
  tool("doneTool", s.on_finish !== "none", { none: "When done", notify: "Notify", sound: "Sound" }[s.on_finish]);
  tool("topTool", s.always_on_top);
  $("empty").hidden = state.steps > 0 || state.recording;
  $("list").hidden = $("head").hidden = $("totals").hidden = !$("empty").hidden;
  drawUpdate();
  drawNow();
  drawTape();
  drawPicked();
  if (!$("settings").hidden) drawSettings();
  if (redrawPop) redrawPop();
}

function key(id, active, word, shortcut) {
  $(id).classList.toggle("stop", active);
  $(id).children[1].textContent = active ? "Stop" : word;
  $(id).dataset.tip = active ? "Stop" : word === "Play" ? "Play these steps" : "Record new steps";
  $(id).dataset.key = shortcut;
}

function tool(id, on, text) {
  $(id).classList.toggle("on", on);
  if (!$(id).hasAttribute("aria-haspopup")) $(id).setAttribute("aria-pressed", String(on));
  if (text) $(id).lastElementChild.textContent = text;
  $(id).setAttribute("aria-label", $(id).lastElementChild.textContent);
}

function span(seconds, plain = false) {
  const s = Math.round(seconds);
  if (plain) return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  return s % 3600 === 0 ? `${s / 3600} h` : s % 60 === 0 ? `${s / 60} min` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function drawNow() {
  if (!state) return;
  let text = state.status;
  if (state.playing && playing.loop) {
    const runs = playing.left !== null ? `${span(playing.left)} left` : playing.loops ? `run ${playing.loop} of ${playing.loops}` : `run ${playing.loop}`;
    text = `Step ${playing.row + 1} of ${rows.length} · ${runs}`;
  } else if (!state.recording && !state.playing && state.steps && state.tone !== "warn" && state.tone !== "accent") {
    text = `${state.status} · ${state.steps} step${state.steps === 1 ? "" : "s"}`;
  }
  $("status").textContent = text;
  $("status").title = text;
  $("status").className = state.tone;
  drawClock();
}

setInterval(() => {
  if (!state || !state.recording || document.hidden) return;
  $("clock").replaceChildren(...bigTime((performance.now() - recordedFrom) / 1000));
  drawTape();
}, 100);

// ------------------------------------------------------------------ steps (only the rows in view exist)
function drawRows() {
  const box = $("list");
  $("rows").style.height = `${rows.length * ROW}px`;
  const first = Math.max(0, Math.floor(box.scrollTop / ROW) - 4);
  const last = Math.min(rows.length, Math.ceil((box.scrollTop + (box.clientHeight || 600)) / ROW) + 4);
  const shown = [];
  for (let i = first; i < last; i++) shown.push(row(i));
  $("rows").replaceChildren(...shown);
}

/** The bottom line of the table: "8 steps: 5 clicks, 3 keys". */
function drawCounts() {
  const n = { click: 0, key: 0, scroll: 0, move: 0 };
  for (const r of rows) n[r[LANE]]++;
  const word = (count, name) => `${count.toLocaleString("en-US")} ${name}${count === 1 ? "" : "s"}`;
  const kinds = [[n.click, "click"], [n.key, "key"], [n.scroll, "scroll"], [n.move, "movement"]].filter(([count]) => count);
  $("counts").textContent = `${word(rows.length, "step")}${kinds.length > 1 ? `: ${kinds.map(([c, name]) => word(c, name)).join(", ")}` : ""}`;
}

function row(i) {
  const r = rows[i];
  const details = el("div", { class: "d" });
  const [main, note] = r[DETAILS].split("  ·  ");
  if (r[LANE] === "key") details.append(...main.split(" + ").map((k) => el("kbd", {}, k)));
  else details.append(main);
  if (note) details.append(el("span", {}, ` ${note}`));
  const before = i ? r[TIME] - rows[i - 1][TIME] - rows[i - 1][LENGTH] : 0;
  const node = el("div", { class: `row cols ${r[LANE]}${picked.has(i) ? " sel" : ""}${i === playing.row ? " on" : ""}`, role: "option",
    "aria-selected": String(picked.has(i)) },
    el("span", { class: "n" }, String(i + 1)),
    el("span", { class: "ico" }, icon(r[ACTION].endsWith("Drag") ? "drag" : r[LANE])),
    el("span", { class: "a" }, r[ACTION].toLowerCase().replace(/^./, (c) => c.toUpperCase())), details,
    el("span", { class: "w", title: r[WINDOW] }, r[WINDOW]),
    el("span", { class: "t" }, before >= 0.005 ? `${before.toFixed(2)} s` : ""), el("span", { class: "t" }, clock(r[TIME])));
  node.style.top = `${i * ROW}px`;
  node.dataset.i = i;
  return node;
}

function follow(i) {
  if (i >= 0) reveal(i);
  drawRows();
}

function reveal(i) {
  const box = $("list");
  if (i * ROW < box.scrollTop) box.scrollTop = i * ROW;
  else if ((i + 1) * ROW > box.scrollTop + box.clientHeight) box.scrollTop = (i + 1) * ROW - box.clientHeight;
}

function choose(i, event = {}) {
  if (i < 0 || i >= rows.length) return;
  if (event.shiftKey && anchor >= 0) {
    picked = new Set();
    for (let k = Math.min(anchor, i); k <= Math.max(anchor, i); k++) picked.add(k);
  } else if (event.ctrlKey || event.metaKey) {
    if (!picked.delete(i)) picked.add(i);
    anchor = i;
  } else {
    picked = new Set([i]);
    anchor = i;
  }
  cursor = i;
  reveal(i);
  drawRows();
  drawPicked();
  drawTape();
}

function drawPicked() {
  const quiet = state && (state.recording || state.playing);
  $("picked").hidden = !picked.size || quiet || !$("settings").hidden || $("list").hidden;
  $("hint").hidden = !$("picked").hidden || quiet || innerWidth < 860;
  $("paste").hidden = quiet || !state || !state.clip;
  $("paste").textContent = state && state.clip > 1 ? `Paste ${state.clip}` : "Paste";
  $("pickedText").textContent = `${picked.size} selected`;
  $("edit").hidden = picked.size !== 1;
}

function removePicked() {
  if (picked.size) ask("delete", { rows: [...picked] });
}

const MODIFIERS = ghost.mac ? { Ctrl: "Ctrl", Alt: "Option", Shift: "Shift", Win: "Cmd" } : { Ctrl: "Ctrl", Alt: "Alt", Shift: "Shift", Win: "Win" };
const SIDES = { ShiftLeft: 0xa0, ShiftRight: 0xa1, ControlLeft: 0xa2, ControlRight: 0xa3, AltLeft: 0xa4, AltRight: 0xa5, MetaLeft: 0x5b, MetaRight: 0x5c };
let listening = null; // the edit window waits for new keys: called with every key event

/** The keys of a step: click the box and press the new ones, or switch Ctrl, Alt, Shift and Win by hand. */
function keyEditor(now) {
  const next = { vk: now.vk, modifiers: [...now.modifiers] };
  const box = el("button", { type: "button", class: "key", onclick: () => listen(!listening) }, now.key);
  const switches = Object.entries(MODIFIERS).map(([name, label]) => el("button", { type: "button", "aria-pressed": "false", onclick: (e) => {
    const on = next.modifiers.includes(name);
    next.modifiers = on ? next.modifiers.filter((m) => m !== name) : [...next.modifiers, name];
    e.currentTarget.setAttribute("aria-pressed", String(!on));
  } }, label));
  let name = now.key;
  const draw = () => {
    box.textContent = listening ? "Press the keys…" : name;
    box.classList.toggle("wait", Boolean(listening));
    switches.forEach((b, i) => b.setAttribute("aria-pressed", String(next.modifiers.includes(Object.keys(MODIFIERS)[i]))));
  };
  async function take(vk, modifiers) {
    listen(false);
    const answer = await ask("key", { vk });
    if (answer && answer.key) {
      name = answer.key;
      Object.assign(next, { vk, modifiers });
    }
    draw();
  }
  function listen(on) {
    ask("listen", { on }); // so that F9 lands here instead of starting a recording
    listening = on ? (event) => {
      if (event.repeat) return;
      const side = SIDES[event.code];
      const held = [event.ctrlKey && "Ctrl", event.altKey && "Alt", event.shiftKey && "Shift", event.metaKey && "Win"].filter(Boolean);
      if (event.type === "keydown" && !side) take(event.keyCode, held);
      else if (event.type === "keyup" && side) take(side, held); // only Shift, say
    } : null;
    draw();
  }
  draw();
  return { next, node: el("div", { class: "field" }, el("span", {}, "Keys (click the box, then press the new ones)"), el("div", { class: "keyedit" }, ...switches, box)) };
}

/** One choice of a few, inside a question. */
function choiceEditor(label, options, value) {
  const next = { value };
  const buttons = options.map(([v, text]) => el("button", { type: "button", "aria-pressed": String(v === value), onclick: (e) => {
    next.value = v;
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget)));
  } }, text));
  return { next, node: el("div", { class: "field" }, el("span", {}, label), el("div", { class: "seg" }, ...buttons)) };
}

async function editPicked() {
  if (picked.size !== 1 || state.recording || state.playing) return;
  const [i] = picked;
  const now = await ask("step", { row: i });
  if (!now) return;
  const boxes = {};
  const field = (name, label, value, step) => {
    boxes[name] = el("input", { type: "number", min: "0", step, value: String(value) });
    return el("label", { class: "field" }, el("span", {}, label), boxes[name]);
  };
  const has = (name) => now[name] !== undefined && now[name] !== null;
  const pair = (...fields) => (fields.length === 1 ? fields[0] : el("div", { class: "pair" }, ...fields));
  const body = [];
  const keys = has("vk") ? keyEditor(now) : null;
  const button = has("button") ? choiceEditor("Mouse button", [["left", "Left"], ["middle", "Middle"], ["right", "Right"]], now.button) : null;
  const way = has("scroll") ? choiceEditor("Direction", [[1, "Up"], [-1, "Down"]], Math.sign(now.scroll)) : null;
  for (const part of [keys, button, way]) if (part) body.push(part.node);
  if (way) body.push(field("scroll", "Amount", Math.abs(now.scroll), "1"));
  if (has("x")) body.push(pair(field("x", has("to_x") ? "From across" : "Across", now.x, "1"), field("y", has("to_y") ? "From down" : "Down", now.y, "1")));
  if (has("to_x")) body.push(pair(field("to_x", "To across", now.to_x, "1"), field("to_y", "To down", now.to_y, "1")));
  const times = [];
  if (has("wait")) times.push(field("wait", "Wait before (seconds)", now.wait, "any"));
  if (has("held")) times.push(field("held", "Hold for (seconds)", now.held, "any"));
  if (times.length) body.push(pair(...times));
  if (!body.length) return tell("Nothing to change", "The first step always starts right away.");
  const answer = await question(`Step ${i + 1} · ${rows[i][ACTION]}`, body, ["Cancel", "Save"]);
  if (listening) { listening = null; ask("listen", { on: false }); }
  if (answer !== "Save") return;
  const change = { row: i };
  for (const [name, box] of Object.entries(boxes)) if (box.value !== "" && box.validity.valid) change[name] = Number(box.value);
  if (keys) Object.assign(change, { vk: keys.next.vk, modifiers: Object.keys(MODIFIERS).filter((m) => keys.next.modifiers.includes(m)) });
  if (button) change.button = button.next.value;
  if (way) change.scroll = (change.scroll || Math.abs(now.scroll)) * way.next.value;
  keepPicked = true;
  await ask("edit", change);
  keepPicked = false;
}

const copyPicked = () => (picked.size ? ask("copy", { rows: [...picked] }) : null);
async function cutPicked() {
  if (!picked.size) return;
  await copyPicked();
  removePicked();
}

/** Below the last selected step, above the first one, or at the end. The new steps are then selected. */
async function paste(above = false) {
  if (!state || !state.clip) return;
  const at = [...picked].sort((a, b) => a - b);
  const answer = await ask("paste", at.length ? { row: above ? at[0] : at.at(-1), above } : {});
  if (!answer || !answer.rows || !answer.rows.length) return;
  picked = new Set(answer.rows);
  anchor = cursor = answer.rows[0];
  reveal(answer.rows.at(-1));
  reveal(answer.rows[0]);
  drawRows();
  drawPicked();
  drawTape();
  $("list").focus();
}
async function duplicatePicked() {
  await copyPicked();
  await paste();
}

function stepMenu(event) {
  const hit = event.target.closest(".row");
  event.preventDefault();
  if (state.recording || state.playing || (!hit && !state.clip)) return;
  if (hit && !picked.has(Number(hit.dataset.i))) choose(Number(hit.dataset.i));
  const item = (text, shortcut, act, off = false) => el("button", { role: "menuitem", disabled: off, onclick: () => { $("pop").hidePopover(); act(); } },
    text, shortcut ? el("kbd", {}, shortcut) : null);
  const pop = $("pop");
  if (pop.matches(":popover-open")) pop.hidePopover();
  pop.className = "menu";
  pop.replaceChildren(...(hit ? [
    item("Edit", "Enter", editPicked, picked.size !== 1), el("hr"),
    item("Copy", `${ctrlKey}C`, copyPicked), item("Cut", `${ctrlKey}X`, cutPicked), item("Duplicate", `${ctrlKey}D`, duplicatePicked), el("hr"),
    item("Paste above", "", () => paste(true), !state.clip), item("Paste below", `${ctrlKey}V`, () => paste(), !state.clip), el("hr"),
    item("Delete", "Del", removePicked),
  ] : [item("Paste at the end", `${ctrlKey}V`, () => { picked.clear(); paste(); })]));
  pop.showPopover();
  const size = pop.getBoundingClientRect();
  pop.style.left = `${Math.min(event.clientX, innerWidth - size.width - 8)}px`;
  pop.style.top = `${Math.min(event.clientY, innerHeight - size.height - 8)}px`;
}

// ------------------------------------------------------------------ tape
function drawTape() {
  const canvas = $("tape");
  // Only the kinds of steps this macro has get a track, so no line stays empty
  const live = Boolean(state && state.recording);
  const lanes = [0, 1, 2].filter((lane) => live || rows.some((r) => Math.min(LANES.indexOf(r[LANE]), 2) === lane));
  canvas.hidden = !lanes.length;
  canvas.style.height = `${33 + lanes.length * 17}px`;
  const width = canvas.clientWidth, height = canvas.clientHeight, dpr = devicePixelRatio;
  if (!width) return;
  if (canvas.width !== Math.round(width * dpr)) canvas.width = Math.round(width * dpr);
  if (canvas.height !== Math.round(height * dpr)) canvas.height = Math.round(height * dpr);
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, width, height);
  const css = getComputedStyle(document.documentElement);
  const colour = (name) => css.getPropertyValue(`--${name}`);
  const { start, length } = tapeSpan();
  const x = (t) => 16 + ((t - start) / length) * (width - 32);
  const head = state && state.recording ? length : playing.row >= 0 ? playing.time : -1;
  // One faint track per kind of step, and a time scale below them
  const floor = height - 22;
  g.fillStyle = colour("line");
  for (let k = 0; k < lanes.length; k++) g.fillRect(16, 16 + k * 17, width - 32, 1);
  const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200].find((s) => (s / length) * (width - 32) >= 72) || 21600;
  g.font = '11px "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif';
  for (let k = 0; k * step <= length + 1e-6; k++) {
    const at = x(start + k * step);
    g.fillStyle = colour("line");
    g.fillRect(at, floor, 1, 5);
    g.fillStyle = colour("faint");
    const label = step < 1 ? clock(k * step) : k * step < 60 ? `${k * step} s` : span(k * step, true);
    if (at + g.measureText(label).width < width - 8) g.fillText(label, at + 4, height - 7);
  }
  const seen = new Set();
  rows.forEach((r, i) => {
    const lane = LANES.indexOf(r[LANE]), left = x(r[TIME]), at = Math.round(left) * 4 + lane;
    if (seen.has(at) && !picked.has(i)) return;
    seen.add(at);
    const passed = !(state && state.playing) || head < 0 || r[TIME] - start <= head;
    g.globalAlpha = passed ? 1 : 0.35;
    const tall = lane === 3 ? 4 : 12, long = Math.max(4, (r[LENGTH] / length) * (width - 32));
    const top = 16 + lanes.indexOf(Math.min(lane, 2)) * 17 - tall / 2;
    g.fillStyle = colour(r[LANE]);
    g.beginPath();
    g.roundRect(left, top, long, tall, Math.min(3, long / 2));
    g.fill();
    if (picked.has(i)) {
      g.strokeStyle = colour("text");
      g.lineWidth = 1.5;
      g.beginPath();
      g.roundRect(left - 2.5, top - 2.5, long + 5, tall + 5, 4);
      g.stroke();
    }
  });
  g.globalAlpha = 1;
  if (head >= 0) {
    const at = x(start + head);
    g.fillStyle = colour(state.recording ? "rec" : "go");
    g.fillRect(at - 1, 5, 2, floor - 5);
    g.beginPath();
    g.arc(at, 6, 4, 0, 7);
    g.fill();
  }
}

function tapeSpan() {
  if (state && state.recording) return { start: 0, length: Math.max(1, (performance.now() - recordedFrom) / 1000) };
  const start = rows.length ? rows[0][TIME] : 0;
  return { start, length: Math.max(0.5, state ? state.duration : 0) };
}

$("tape").addEventListener("click", (event) => {
  if (!rows.length || !state || state.recording) return;
  const { start, length } = tapeSpan();
  const t = start + ((event.offsetX - 16) / ($("tape").clientWidth - 32)) * length;
  let best = 0;
  rows.forEach((r, i) => { if (Math.abs(r[TIME] - t) < Math.abs(rows[best][TIME] - t)) best = i; });
  choose(best);
});

// ------------------------------------------------------------------ my macros
function drawLibrary() {
  const words = $("find").value.trim().toLowerCase();
  $("find").hidden = macros.length < 8 && !words;
  const found = macros.filter((m) => m.name.toLowerCase().includes(words));
  $("library").replaceChildren(...found.map((m) =>
    el("button", { "aria-current": String(Boolean(state) && m.path === state.file), title: m.name,
      onclick: () => { showSettings(false); ask("open", { path: m.path }); } }, el("span", {}, m.name))));
  if (!found.length) $("library").append(el("p", {}, macros.length ? "Nothing matches." : "Macros you save appear here."));
}

function fit() {
  const open = sideOpen === null ? innerWidth >= 900 : sideOpen;
  document.body.classList.toggle("narrow", !open);
  drawRows();
  drawTape();
}

// ------------------------------------------------------------------ small panels
let redrawPop = null;

function openPop(anchorId, kind, draw) {
  const pop = $("pop");
  if (pop.matches(":popover-open")) return pop.hidePopover();
  pop.className = kind;
  redrawPop = draw;
  draw();
  pop.showPopover();
  const at = $(anchorId).getBoundingClientRect(), size = pop.getBoundingClientRect();
  pop.style.left = `${Math.max(12, Math.min(at.left, innerWidth - size.width - 12))}px`;
  pop.style.top = `${at.top > innerHeight / 2 ? Math.max(12, at.top - size.height - 8) : at.bottom + 6}px`;
}
$("pop").addEventListener("toggle", (event) => { if (event.newState === "closed") redrawPop = null; });

function seg(options, value, onpick) {
  return el("div", { class: "seg", role: "group" }, ...options.map(([v, text]) =>
    el("button", { "aria-pressed": String(v === value), onclick: () => onpick(v) }, text)));
}

/** Redraws a panel, but never a text box that is being typed in. */
function fill(pop, ...children) {
  if (pop.contains(document.activeElement) && document.activeElement.matches("input")) return;
  const at = [...pop.querySelectorAll("button")].indexOf(document.activeElement);
  pop.replaceChildren(...children.filter(Boolean));
  if (at >= 0) pop.querySelectorAll("button")[at]?.focus();
}

const CHOICES = {
  start_delay: { title: "Countdown", help: "Time to switch to another app before it plays.", options: [[0, "Off"], [3, "3 s"], [5, "5 s"]] },
  humanize_pct: { title: "Natural timing", help: "Varies each pause a little.", options: [[0, "Off"], [5, "Light"], [15, "Strong"]] },
  on_finish: { title: "When it's done", help: "", options: [["none", "Nothing"], ["notify", "Notify"], ["sound", "Sound"]] },
};

const MODE_HELP = {
  background: "Plays inside the app on its own, so you can keep using your mouse and keyboard.",
  foreground: "Moves your real mouse and presses real keys. For apps that ignore background clicks.",
};

const modePop = () => fill($("pop"), el("h3", {}, "How should it play?"),
  seg([["background", "In background"], ["foreground", "Real mouse"]], state.settings.playback_mode, (v) => set({ playback_mode: v })),
  el("p", { class: "field hint" }, MODE_HELP[state.settings.playback_mode]));

/** A small panel with one choice: the same setting as on the settings page. */
const choicePop = (name) => () => {
  const { title, help, options } = CHOICES[name];
  fill($("pop"), el("h3", {}, title), seg(options, state.settings[name], (v) => set({ [name]: v })), help ? el("p", { class: "field hint" }, help) : null);
};

function speedPop() {
  const now = state.settings.speed;
  const range = $("pop").querySelector("input");
  if (range && document.activeElement === range) {
    $("pop").querySelector("output").textContent = speedText(now);
    return;
  }
  const step = (way) => () => set({ speed: state.settings.speed + way * 0.05 });
  fill($("pop"), el("h3", {}, "Speed"),
    el("div", { class: "speed" }, el("button", { "aria-label": "Slower", onclick: step(-1) }, "−"),
      el("output", {}, speedText(now)), el("button", { "aria-label": "Faster", onclick: step(1) }, "+")),
    el("input", { type: "range", min: "0.25", max: "5", step: "0.05", value: String(now), "aria-label": "Speed",
      oninput: (e) => set({ speed: Number(e.target.value) }) }),
    seg([[0.5, "0.5×"], [1, "1×"], [2, "2×"], [4, "4×"]], now, (v) => set({ speed: v })));
}

function repeatPop() {
  const s = state.settings, timed = s.run_limit_mode === "time";
  const box = (name, value, parse) => el("input", { type: "text", value, onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
    onchange: (e) => { const v = parse(e.target.value); if (v !== null) set({ [name]: v }); e.target.blur(); } });
  const number = (text) => (text.trim() === "" || Number.isNaN(Number(text)) ? null : Number(text));
  fill($("pop"), el("h3", {}, "How often should it run?"),
    seg([["count", "A number of times"], ["time", "For a time"]], s.run_limit_mode, (v) => set({ run_limit_mode: v })),
    el("div", { class: "pair" },
      timed ? el("label", { class: "field" }, el("span", {}, "Run for (5m, 1h)"), box("run_duration", span(s.run_duration).replace(/ (h|min)$/, (m) => m.trim()[0]), (t) => t))
        : el("label", { class: "field" }, el("span", {}, "Times (0 = no end)"), box("repeat_count", String(s.repeat_count), number)),
      el("label", { class: "field" }, el("span", {}, "Pause between (s)"), box("loop_delay", String(s.loop_delay), number))),
    state.estimate ? el("p", { class: "field hint" }, `Takes ${state.estimate}`.replace("Takes about", timed ? "That is about" : "Takes about")) : null);
}

async function windowsPop() {
  const windows = await ask("windows");
  if (!windows) return;
  let words = "";
  const list = el("div", { class: "scroller", role: "listbox" });
  const draw = () => {
    const chosen = state.targets.map((t) => t.hwnd);
    const item = (name, title, on, act) => el("button", { role: "option", "aria-selected": String(on), onclick: act },
      el("span", { class: "tick" }), el("div", {}, el("b", {}, name), title ? el("small", {}, title) : null));
    const found = windows.filter((w) => `${w.app} ${w.title}`.toLowerCase().includes(words));
    list.replaceChildren(
      ...(words ? [] : [item("Every window", "Record and play wherever you click", !chosen.length, () => ask("target", { windows: [] }))]),
      ...found.map((w) => item(w.app.replace(/\.exe$/i, ""), w.title, chosen.includes(w.hwnd), (e) => {
        const many = e.ctrlKey || e.metaKey;
        const next = !many ? [w.hwnd] : chosen.includes(w.hwnd) ? chosen.filter((h) => h !== w.hwnd) : [...chosen, w.hwnd];
        ask("target", { windows: next });
        if (!many) $("pop").hidePopover();
      })));
  };
  openPop("target", "windows", draw);
  if (!$("pop").matches(":popover-open")) return;
  const find = el("input", { type: "search", placeholder: "Find a window", "aria-label": "Find a window",
    oninput: (e) => { words = e.target.value.trim().toLowerCase(); draw(); } });
  $("pop").replaceChildren(find, list, el("p", {}, `Hold ${ghost.mac ? "⌘" : "Ctrl"} to choose several and play in all of them.`));
  find.focus();
}

// ------------------------------------------------------------------ settings
const toggle = (on, act, name) => el("button", { class: "switch", role: "switch", "aria-checked": String(on), "aria-label": name, onclick: () => act(!on) });
const option = (title, text, control) => el("div", { class: "opt" }, el("div", {}, el("b", {}, title), text ? el("p", {}, text) : null), control);

function drawSettings() {
  const s = state.settings;
  const sw = (name, title, text) => option(title, text, toggle(s[name], (on) => set({ [name]: on }), title));
  const place = ghost.mac ? "menu bar" : "tray";
  const at = $("page").scrollTop, focus = [...$("page").querySelectorAll("button")].indexOf(document.activeElement);
  $("page").replaceChildren(
    el("section", {}, el("h2", {}, "Shortcuts"), ...Object.entries(state.keys).map(keyOption)),
    el("section", {}, el("h2", {}, "Recording"),
      option("Record from", "Only counts when you have chosen a window.",
        seg([["target", "That window"], ["all", "Every window"]], s.record_scope, (v) => set({ record_scope: v }))),
      sw("record_mouse_moves", "Mouse movement", "Also record the path of the mouse. Needed for drawing and hover menus; makes long lists."),
      sw("minimize_on_record", "Hide Ghost while recording"),
      option("Clean up", "Remove every recorded mouse movement from this macro.", el("button", { onclick: () => ask("trim") }, "Remove movements"))),
    el("section", {}, el("h2", {}, "Playing"),
      option("How it plays", MODE_HELP[s.playback_mode],
        seg([["background", "In background"], ["foreground", "Real mouse"]], s.playback_mode, (v) => set({ playback_mode: v }))),
      sw("scale_coordinates", "Follow the window's size", "Clicks land on the same spot when the window is bigger or smaller than before."),
      ...Object.entries(CHOICES).map(([name, c]) => option(c.title, c.help, seg(c.options, s[name], (v) => set({ [name]: v })))),
      sw("minimize_on_play", "Hide Ghost while playing")),
    el("section", {}, el("h2", {}, "Ghost"),
      option("Look", "", seg([["Dark", "Dark"], ["Light", "Light"], ["System", "Automatic"]], s.appearance_mode, (v) => set({ appearance_mode: v }))),
      sw("close_to_tray", `Keep running in the ${place} when closed`, "Shortcuts keep working. Exit in its menu quits Ghost."),
      option(ghost.mac ? "Open at login" : "Start with Windows", "", toggle(state.autostart, autostart, "Start with the computer")),
      sw("always_on_top", "Stay above other windows"),
      sw("check_updates", "Tell me about new versions", "Asks GitHub when Ghost opens. Nothing about you is sent."),
      option(state.test_build ? "Test build" : `Version ${state.version}`, state.status.includes("version") || state.status.includes("test build") || state.status.includes("GitHub") ? state.status : "",
        el("button", { onclick: () => ask("check_updates") }, "Check for updates")),
      option("Macros folder", "", el("button", { onclick: () => ghost.do("openFolder") }, "Open folder"))));
  $("page").scrollTop = at;
  if (focus >= 0) $("page").querySelectorAll("button")[focus]?.focus();
}

let keyProblem = "";
function keyOption([action, k]) {
  const waiting = capturing === action;
  const problem = waiting ? keyProblem : k.ok ? "" : "Another app uses this one.";
  const row = option(k.name, null, el("button", { class: `keybox${waiting ? " wait" : ""}`, onclick: () => capture(waiting ? "" : action) },
    waiting ? "Press a key…" : k.label));
  if (problem) row.firstElementChild.append(el("p", { class: "problem" }, problem));
  if (!waiting && !k.ok && k.fix.key) row.lastElementChild.before(el("button", { class: "link", onclick: () => ask("use_key", { action }) }, `Use ${k.fix.label}`));
  return row;
}

function capture(action) {
  capturing = action;
  keyProblem = "";
  ask("capture", { action });
  drawSettings();
}

async function autostart(on) {
  const answer = await ask("autostart", { on });
  if (answer && answer.blocked && await question("Windows blocked the startup setting",
    "You can still do it yourself: put a shortcut to Ghost in your Startup folder.", ["Not now", "Open the folder"]) === "Open the folder") {
    ghost.do("openStartup", answer.blocked);
  }
}

function showSettings(on) {
  if (capturing) capture("");
  $("settings").hidden = !on;
  $("studio").hidden = on;
  if (on) drawSettings(); else fit();
  drawPicked();
}

// ------------------------------------------------------------------ questions
let answering = Promise.resolve();

/** Shows a question and gives back the button's text; "" when it was closed. The last button is the main one. */
function question(title, body, buttons) {
  const run = () => new Promise((resolve) => {
    const box = $("ask");
    const content = typeof body === "string" ? [el("p", {}, body)] : body;
    box.returnValue = "";
    box.replaceChildren(el("form", { method: "dialog" }, el("h2", {}, title), ...content,
      el("div", { class: "buttons" }, ...buttons.map((text, i) =>
        el("button", { type: i === buttons.length - 1 ? "submit" : "button", class: i === buttons.length - 1 ? "primary" : "",
          onclick: (e) => { e.preventDefault(); box.close(text); } }, text)))));
    box.onclose = () => resolve(box.returnValue);
    if ($("pop").matches(":popover-open")) $("pop").hidePopover();
    box.showModal();
    (box.querySelector("input") || box.querySelector(".primary")).focus();
  });
  answering = answering.then(run, run);
  return answering;
}
const tell = (title, text) => question(title, text, ["OK"]);

async function save() {
  let answer = await ask("save");
  if (answer && answer.ask) answer = await ghost.do("saveAs");
  return Boolean(answer && answer.saved);
}

let asking = false;
async function askToSave({ cmd, args, before, name, steps }) {
  if (asking) return;
  asking = true;
  const answer = await question("Save your macro first?", `${name} has ${steps} step${steps === 1 ? "" : "s"} that aren't saved. Save before you ${before}?`,
    ["Cancel", "Don't save", "Save"]);
  asking = false;
  if (answer === "Don't save" || (answer === "Save" && await save())) ask(cmd, { ...args, force: true });
}

async function askPermission({ page, name, why }) {
  const text = `macOS needs your OK before Ghost can ${why}.\n\nIn System Settings › Privacy & Security › ${name}, switch on Ghost. Then quit Ghost and open it again.`;
  if (await question("Permission needed", text, ["Not now", "Open settings"]) === "Open settings") ask("open_privacy", { page });
}

function drawUpdate() {
  const u = state && state.update;
  $("update").hidden = !u;
  if (!u) return;
  const loading = u.state !== "available";
  $("updateText").textContent = u.state === "downloading" ? `Downloading version ${u.version}… ${Math.round(download * 100)}%`
    : u.state === "installing" ? "Installing. Ghost closes and opens again." : `Version ${u.version} is available`;
  for (const id of ["updateNotes", "updateSkip", "updateNow"]) $(id).hidden = loading;
}

// ------------------------------------------------------------------ hints: what a button does, and its shortcut
const ctrlKey = ghost.mac ? "⌘" : "Ctrl + ";
const hints = { undo: ["Undo", "Z"], redo: ["Redo", "Y"], save: ["Save", "S"], new: ["New macro", "N"], openFile: ["Open a file", "O"],
  panel: ["Show or hide my macros"], pick: ["Click a window to choose it"], modeChip: ["How it plays"], speedChip: ["Speed"], repeatChip: ["How often it runs"],
  scopeTarget: ["Record only what you do in the chosen window"], scopeAll: ["Record what you do anywhere"],
  pathTool: ["Also record how the mouse moves"], countTool: ["Wait before playing"], naturalTool: ["Vary each pause a little"],
  copy: ["Copy", "C"], paste: ["Put the copied steps below the selected one", "V"],
  hideTool: ["Hide Ghost while recording and playing"], doneTool: ["When playing is done"], topTool: ["Keep Ghost above other windows"] };
for (const [id, [text, letter]] of Object.entries(hints)) {
  $(id).dataset.tip = text;
  if (letter) $(id).dataset.key = ctrlKey + letter;
}
let hintTimer = 0;

function hint(event) {
  clearTimeout(hintTimer);
  $("tip").hidden = true;
  const on = event.target.closest && event.target.closest("[data-tip]");
  if (!on || event.type === "pointerdown" || (event.type === "focusin" && !on.matches(":focus-visible"))) return;
  hintTimer = setTimeout(() => {
    $("tip").replaceChildren(on.dataset.tip, ...(on.dataset.key ? [el("kbd", {}, on.dataset.key)] : []));
    $("tip").hidden = false;
    const at = on.getBoundingClientRect(), size = $("tip").getBoundingClientRect();
    const left = at.left + (at.width - size.width) / 2, below = at.bottom + 8;
    $("tip").style.left = `${Math.max(8, Math.min(left, innerWidth - size.width - 8))}px`;
    $("tip").style.top = `${below + size.height > innerHeight ? at.top - size.height - 8 : below}px`;
  }, 250);
}
for (const type of ["pointerover", "pointerdown", "focusin", "focusout"]) document.addEventListener(type, hint);
document.addEventListener("pointerleave", hint);

// ------------------------------------------------------------------ mouse and keyboard
const clicks = {
  new: () => { showSettings(false); ask("new"); }, save, undo: () => ask("undo"), redo: () => ask("redo"), openFile: () => ghost.do("openFile"),
  record: () => ask("record"), play: () => ask("play"), pick: () => ask("pick"), target: windowsPop, delete: removePicked, edit: editPicked,
  copy: copyPicked, paste: () => paste(),
  openSettings: () => showSettings($("settings").hidden), closeSettings: () => showSettings(false),
  panel: () => { sideOpen = document.body.classList.contains("narrow"); fit(); },
  modeChip: () => openPop("modeChip", "", modePop), speedChip: () => openPop("speedChip", "", speedPop), repeatChip: () => openPop("repeatChip", "", repeatPop),
  scopeAll: () => set({ record_scope: "all" }),
  scopeTarget: () => { set({ record_scope: "target" }); if (!state.targets.length) windowsPop(); }, // there is none yet: choose it
  pathTool: () => set({ record_mouse_moves: !state.settings.record_mouse_moves }),
  topTool: () => set({ always_on_top: !state.settings.always_on_top }),
  hideTool: () => { const on = !(state.settings.minimize_on_record || state.settings.minimize_on_play); set({ minimize_on_record: on, minimize_on_play: on }); },
  countTool: () => openPop("countTool", "", choicePop("start_delay")), naturalTool: () => openPop("naturalTool", "", choicePop("humanize_pct")),
  doneTool: () => openPop("doneTool", "", choicePop("on_finish")),
  updateNow: () => ask("update"), updateSkip: () => ask("skip_update"), updateNotes: () => ghost.do("openPage", state.update.page),
};
for (const [id, act] of Object.entries(clicks)) $(id).addEventListener("click", () => act());
$("find").addEventListener("input", drawLibrary);
$("list").addEventListener("scroll", drawRows, { passive: true });
$("list").addEventListener("mousedown", (event) => {
  const hit = event.target.closest(".row");
  if (event.button === 0 && hit) choose(Number(hit.dataset.i), event);
  else if (event.button === 0 && event.offsetX < $("list").clientWidth) { picked.clear(); drawRows(); drawPicked(); }
});
$("list").addEventListener("dblclick", editPicked);
$("list").addEventListener("contextmenu", stepMenu);
addEventListener("resize", fit);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", paint);

for (const type of ["keydown", "keyup"]) {
  addEventListener(type, (event) => { // before anything else: Escape and Tab can be the new key too
    if (!listening) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    listening(event);
  }, true);
}

addEventListener("keydown", async (event) => {
  if (capturing) {
    event.preventDefault();
    if (event.code === "Escape") return capture("");
    if (/^(Control|Shift|Alt|Meta|CapsLock|NumLock)/.test(event.code)) return;
    const mods = [event.ctrlKey && "CTRL", event.metaKey && ghost.mac && "CMD", event.altKey && "ALT", event.shiftKey && "SHIFT"].filter(Boolean);
    const answer = await ask("capture", { action: capturing, code: event.code, mods });
    if (answer && answer.done) capturing = "";
    keyProblem = (answer && answer.problem) || "";
    return drawSettings();
  }
  if ($("ask").open || event.target.matches("input")) return;
  const ctrl = event.ctrlKey || event.metaKey, k = event.key.toLowerCase();
  const act = ctrl && k === "z" ? (event.shiftKey ? clicks.redo : clicks.undo) : ctrl && k === "y" ? clicks.redo
    : ctrl && event.shiftKey && k === "s" ? () => ghost.do("saveAs") : ctrl && k === "s" ? save
    : ctrl && k === "n" ? clicks.new : ctrl && k === "o" ? clicks.openFile
    : k === "escape" && !$("settings").hidden ? clicks.closeSettings
    : ctrl && $("settings").hidden && !event.shiftKey ? { c: copyPicked, x: cutPicked, v: () => paste(), d: duplicatePicked }[k] || null : null;
  if (act) { event.preventDefault(); return act(); }
  if (document.activeElement !== $("list")) return;
  const page = Math.floor($("list").clientHeight / ROW) - 1;
  const move = { arrowdown: 1, arrowup: -1, pagedown: page, pageup: -page, home: -Infinity, end: Infinity }[k];
  if (move) choose(Math.max(0, Math.min(rows.length - 1, cursor + move)), { shiftKey: event.shiftKey });
  else if (ctrl && k === "a") { picked = new Set(rows.keys()); drawRows(); drawPicked(); }
  else if (k === "delete" || k === "backspace") removePicked();
  else if (k === "enter") editPicked();
  else return;
  event.preventDefault();
});
addEventListener("blur", () => { if (capturing) capture(""); });

function paint() {
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.className = dark ? "dark" : "light";
  drawTape();
}

document.body.classList.toggle("mac", ghost.mac);
paint();
fit();
ghost.do("hello").then((answer) => { macros = answer.library; drawLibrary(); }, (error) => tell("Ghost's engine didn't start", clean(error)));
