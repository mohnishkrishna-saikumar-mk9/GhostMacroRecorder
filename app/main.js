// Ghost's window. The recording and playing is done by the engine (../src/engine.py), a program without
// a window that this one starts and talks to: one JSON object per line.
"use strict";

const { app, BrowserWindow, Menu, Notification, Tray, dialog, ipcMain, nativeImage, nativeTheme, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");

const IS_MAC = process.platform === "darwin";
const NAME = "Ghost Macro Recorder";
const REPO = "https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder";
const image = (file) => path.join(__dirname, "img", file);

app.setName(NAME);
app.setAppUserModelId("GhostMacroRecorder.Desktop.1");
// The browser part keeps its own files apart from the macros and settings
const base = process.env.APPDATA || app.getPath("appData");
app.setPath("userData", path.join(base, "GhostMacroRecorder", "window"));
app.commandLine.appendSwitch("disable-features", "CalculateNativeWinOcclusion");

let win = null;
let tray = null;
let engine = null;
let state = null;
let library = { folder: "" };
let quitting = false;
let nextId = 1;
const waiting = new Map();

if (!app.requestSingleInstanceLock()) app.exit(0); // the running copy shows itself instead
app.on("second-instance", () => show());

// ------------------------------------------------------------------ engine
function engineCommand() {
  if (app.isPackaged) {
    const exe = IS_MAC ? "GhostEngine" : "GhostEngine.exe";
    return [path.join(process.resourcesPath, "engine", exe), []];
  }
  const root = path.join(__dirname, "..");
  const own = path.join(root, ".venv", IS_MAC ? "bin/python" : "Scripts\\python.exe");
  return [process.env.GHOST_PYTHON || (fs.existsSync(own) ? own : "python"), [path.join(root, "main.py")]];
}

function startEngine() {
  const [program, args] = engineCommand();
  const env = { ...process.env, GHOST_WINDOW_PID: String(process.pid) };
  if (app.isPackaged) env.GHOST_APP = process.execPath;
  engine = spawn(program, args, { env, windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
  engine.stdin.on("error", () => {});
  engine.on("error", (error) => engineGone(error.message));
  engine.on("exit", (code) => engineGone(`It ended with code ${code}.`));
  readline.createInterface({ input: engine.stdout }).on("line", (line) => {
    let message;
    try { message = JSON.parse(line); } catch { return; }
    if (message.event) onEvent(message.event, message.data);
    else if (waiting.has(message.id)) {
      const { resolve, reject } = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) reject(new Error(message.error)); else resolve(message.result);
    }
  });
}

function engineGone(why) {
  if (quitting || !engine) return;
  engine = null;
  for (const { reject } of waiting.values()) reject(new Error("Ghost's engine stopped."));
  waiting.clear();
  const choice = dialog.showMessageBoxSync({
    type: "error", title: NAME, message: "Ghost's engine stopped", noLink: true,
    detail: `${why}\n\nSaved macros are safe. Start it again?`, buttons: ["Start again", "Quit"], defaultId: 0,
  });
  if (choice === 1) return leave();
  startEngine();
  if (win) win.reload();
}

function ask(cmd, args = {}) {
  if (!engine) return Promise.reject(new Error("Ghost's engine isn't running."));
  const id = nextId++;
  return new Promise((resolve, reject) => {
    waiting.set(id, { resolve, reject });
    engine.stdin.write(JSON.stringify({ id, cmd, args }) + "\n");
  });
}

function onEvent(event, data) {
  if (event === "state") onState(data);
  else if (event === "window") return moveWindow(data);
  else if (event === "notify") return notify(data);
  else if (event === "beep") return shell.beep();
  else if (event === "bye") return leave();
  else if (event === "confirm" || event === "permission" || event === "problem") show();
  if (win && !win.isDestroyed()) win.webContents.send("ghost", event, data);
}

function onState(next) {
  const before = state;
  state = next;
  const now = next.recording ? "recording" : next.playing ? "playing" : "idle";
  if (tray && now !== tray.now) {
    tray.now = now;
    tray.setImage(trayIcon(now));
    tray.setToolTip(now === "idle" ? NAME : `${NAME} · ${now}`);
  }
  if (!before || before.settings.appearance_mode !== next.settings.appearance_mode) {
    nativeTheme.themeSource = next.settings.appearance_mode.toLowerCase();
  }
  if (win && (!before || before.settings.always_on_top !== next.settings.always_on_top)) {
    win.setAlwaysOnTop(next.settings.always_on_top);
  }
}

// ------------------------------------------------------------------ window
const colours = () => (nativeTheme.shouldUseDarkColors ? { bg: "#0d0e12", text: "#a3a9b6" } : { bg: "#f3f3f6", text: "#5b606c" });

function createWindow() {
  const { bg, text } = colours();
  win = new BrowserWindow({
    width: 1120, height: 760, minWidth: 760, minHeight: 620, show: false, title: NAME, backgroundColor: bg,
    icon: IS_MAC ? undefined : image("app.ico"),
    titleBarStyle: "hidden", titleBarOverlay: IS_MAC ? undefined : { color: "#00000000", symbolColor: text, height: 44 },
    trafficLightPosition: { x: 16, y: 15 },
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true,
                      nodeIntegration: false, backgroundThrottling: true, spellcheck: false },
  });
  win.loadFile(path.join(__dirname, "ui", "index.html"));
  win.once("ready-to-show", () => { if (!process.argv.includes("--tray")) win.show(); });
  win.on("close", (event) => {
    if (quitting) return;
    event.preventDefault();
    if (state && state.settings.close_to_tray) win.hide(); else quit();
  });
  // Ghost only ever shows its own page
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
}

nativeTheme.on("updated", () => {
  if (!win || win.isDestroyed()) return;
  const { bg, text } = colours();
  win.setBackgroundColor(bg);
  if (!IS_MAC) win.setTitleBarOverlay({ color: "#00000000", symbolColor: text, height: 44 });
});

function show() {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

function moveWindow(how) {
  if (!win || win.isDestroyed()) return;
  if (how === "minimize") win.minimize();
  else if (how === "quiet") win.showInactive(); // it is on another desktop: don't pull the user there
  else show();
}

function handle() {
  const raw = win.getNativeWindowHandle();
  return IS_MAC ? 0 : raw.length >= 8 ? Number(raw.readBigUInt64LE()) : raw.readUInt32LE();
}

function notify({ title, body }) {
  if (!Notification.isSupported()) return;
  const note = new Notification({ title, body, icon: image("ghost.png") });
  note.on("click", show);
  note.show();
}

const trayIcon = (now) => {
  const icon = nativeImage.createFromPath(image(`tray-${now}.png`));
  return IS_MAC ? icon.resize({ width: 18, height: 18 }) : icon;
};

function createTray() {
  tray = new Tray(trayIcon("idle"));
  tray.now = "idle";
  tray.setToolTip(NAME);
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Show Ghost", click: show },
    { label: "Record / Stop", click: () => ask("record").catch(() => {}) },
    { label: "Play / Stop", click: () => ask("play").catch(() => {}) },
    { type: "separator" },
    { label: "Exit", click: quit },
  ]));
  if (!IS_MAC) tray.on("click", show);
}

// ------------------------------------------------------------------ leaving
function quit() {
  if (engine) ask("quit").catch(() => {}); // the engine asks about unsaved work, then says "bye"
  else leave();
}

function leave() {
  quitting = true;
  if (engine) engine.stdin.end();
  app.exit(0);
}

app.on("before-quit", (event) => {
  if (quitting) return;
  event.preventDefault();
  quit();
});
app.on("window-all-closed", () => {});
app.on("activate", show);

// ------------------------------------------------------------------ requests from the page
const macroFilter = [{ name: "Ghost macro", extensions: ["json"] }];

const actions = {
  async hello() {
    library = await ask("hello", { window: handle() });
    return library;
  },
  async saveAs() {
    const name = state && state.file ? state.file : path.join(library.folder, "My macro.json");
    const { canceled, filePath } = await dialog.showSaveDialog(win, { title: "Save macro", defaultPath: name, filters: macroFilter });
    return canceled ? {} : ask("save", { path: filePath });
  },
  async openFile() {
    const { canceled, filePaths } = await dialog.showOpenDialog(win, {
      title: "Open macro", defaultPath: library.folder, filters: macroFilter, properties: ["openFile"] });
    if (!canceled) await ask("open", { path: filePaths[0] });
  },
  openFolder: () => shell.openPath(library.folder),
  openStartup: (folder) => (/[\\/]Startup$/.test(String(folder)) ? shell.openPath(folder) : ""),
  openPage: (page) => (String(page).startsWith(REPO + "/") ? shell.openExternal(page) : undefined),
};

const fromPage = (event) => win && event.senderFrame === win.webContents.mainFrame;
ipcMain.handle("ask", (event, cmd, args) => (fromPage(event) ? ask(String(cmd), args || {}) : undefined));
ipcMain.handle("do", (event, name, value) =>
  (fromPage(event) && Object.hasOwn(actions, name) ? actions[name](value) : undefined));

app.whenReady().then(() => {
  Menu.setApplicationMenu(IS_MAC ? Menu.buildFromTemplate([{ role: "appMenu" }, { role: "editMenu" }, { role: "windowMenu" }]) : null);
  if (!app.isPackaged && !fs.existsSync(path.join(__dirname, "..", "main.py"))) return app.exit(1);
  // The page starts in the right colours: read the theme before the engine is up
  try {
    const saved = JSON.parse(fs.readFileSync(path.join(base, "GhostMacroRecorder", "config.json"), "utf8"));
    nativeTheme.themeSource = String(saved.appearance_mode).toLowerCase();
  } catch { nativeTheme.themeSource = "dark"; }
  startEngine();
  createWindow();
  createTray();
});
