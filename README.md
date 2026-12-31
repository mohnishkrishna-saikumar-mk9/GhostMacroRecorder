<p align="center">
  <img src="docs/art/banner.svg" alt="Ghost Macro Recorder — Record once. Run in the background." width="100%">
</p>

<p align="center">
  <b>A free Windows macro recorder that replays your clicks and keys inside one app in the background while you keep working.</b><br>
  🌐 Website: <a href="https://ghostmacrorecorder.pages.dev"><b>ghostmacrorecorder.pages.dev</b></a>
  · <a href="https://ghostmacrorecorder.pages.dev/features.html">Features</a>
  · <a href="https://ghostmacrorecorder.pages.dev/releases.html">Releases</a>
  · <a href="https://ghostmacrorecorder.pages.dev/help.html">Help &amp; questions</a>
</p>

<p align="center">
  <a href="https://ghostmacrorecorder.pages.dev"><img src="https://img.shields.io/badge/Website-ghostmacrorecorder.pages.dev-ffb020?style=for-the-badge&logo=cloudflare&logoColor=white&labelColor=14161a" alt="Website"></a>
</p>

<p align="center">
  <a href="https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/releases/latest/download/GhostMacroRecorder-Setup.exe">
    <img src="https://img.shields.io/badge/Download_for_Windows-Setup.exe-ffb020?style=for-the-badge&logo=windows&logoColor=white&labelColor=14161a" alt="Download for Windows">
  </a>
</p>

<p align="center">
  <a href="https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/releases/latest"><img src="https://img.shields.io/github/v/release/mohnishkrishna-saikumar-mk9/GhostMacroRecorder?style=flat-square&color=ffb020&label=version" alt="Latest version"></a>
  <a href="https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/releases"><img src="https://img.shields.io/github/downloads/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/total?style=flat-square&color=3ddc97&label=downloads" alt="Downloads"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-4cc9f0?style=flat-square&logo=windows&logoColor=white" alt="Windows 10 and 11">
  <a href="https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/release.yml?style=flat-square&label=build" alt="Build status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-b388ff?style=flat-square" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/no-telemetry-868d98?style=flat-square" alt="No telemetry">
</p>

<p align="center">
  <a href="#-what-it-can-do"><img src="https://img.shields.io/badge/Features-1b1e23?style=for-the-badge&logo=sparkfun&logoColor=ffb020" alt="Features"></a>
  <a href="#-download--install"><img src="https://img.shields.io/badge/Install-1b1e23?style=for-the-badge&logo=windows&logoColor=ffb020" alt="Install"></a>
  <a href="#-how-to-use"><img src="https://img.shields.io/badge/How_to_use-1b1e23?style=for-the-badge&logo=readthedocs&logoColor=ffb020" alt="How to use"></a>
  <a href="#-privacy"><img src="https://img.shields.io/badge/Privacy-1b1e23?style=for-the-badge&logo=shieldsdotio&logoColor=ffb020" alt="Privacy"></a>
</p>

## 👻 Why "Ghost"?

Most macro tools take over your computer while they run: the cursor jumps around, keys get typed into
whatever window is in front, and you have to sit and wait.

Ghost Macro Recorder works like a ghost in the background. It sends the recorded clicks, drags,
scrolls and key presses **directly to the window you picked**, without moving your real mouse or
stealing keyboard focus. Start a macro, then switch to another app and carry on working.

## ✨ What it can do

<table>
  <tr>
    <td width="50%"><img src="docs/art/feature-deck.svg" alt="Record and play like a tape deck" width="100%"></td>
    <td width="50%"><img src="docs/art/feature-ghost.svg" alt="Plays in the background" width="100%"></td>
  </tr>
  <tr>
    <td><img src="docs/art/feature-target.svg" alt="Point it at any app" width="100%"></td>
    <td><img src="docs/art/feature-repeat.svg" alt="Repeat or run for a set time" width="100%"></td>
  </tr>
  <tr>
    <td><img src="docs/art/feature-timer.svg" alt="Countdown and human timing" width="100%"></td>
    <td><img src="docs/art/feature-keys.svg" alt="Hotkeys that work anywhere" width="100%"></td>
  </tr>
  <tr>
    <td><img src="docs/art/feature-steps.svg" alt="See and edit every step" width="100%"></td>
    <td><img src="docs/art/feature-app.svg" alt="Made for everyday use" width="100%"></td>
  </tr>
</table>

<details>
  <summary><b>📸 See the actual app</b></summary>
  <br>
  <p align="center"><img src="docs/screenshot-dark.png" alt="Ghost Macro Recorder main window" width="900"></p>
</details>

## ⬇ Download & install

1. Click **[Download for Windows](https://github.com/mohnishkrishna-saikumar-mk9/GhostMacroRecorder/releases/latest/download/GhostMacroRecorder-Setup.exe)** — it downloads **`GhostMacroRecorder-Setup.exe`** straight away.
   (All versions and release notes: [Releases](../../releases).)
2. Run the installer and follow the steps.
3. Launch **Ghost Macro Recorder** from the Start Menu (or the desktop shortcut, if you ticked it).

### On a Mac

Needs **macOS 12 or newer**. Take the `.dmg` for your Mac from the [Releases](../../releases) page:
`GhostMacroRecorder-Mac-AppleSilicon.dmg` (M1 and later) or `GhostMacroRecorder-Mac-Intel.dmg`.

1. Open the `.dmg` and drag **Ghost Macro Recorder** onto **Applications**.
2. The app isn't notarized by Apple, so macOS blocks it the first time. Try to open it once, then go to
   *System Settings → Privacy & Security* and click **Open Anyway**.
3. macOS asks for two permissions the first time you record and play: **Input Monitoring** (to see your clicks and
   keys while recording) and **Accessibility** (to click and type for you). Switch Ghost on in both, then quit and
   reopen it. After an update macOS may ask again.

What is different from Windows:

- **Background mode depends on the app.** macOS has no official way to click in a window that isn't in front, and many
  apps ignore it. Keys work more often than clicks. If nothing happens, use **Foreground**.
- The hotkeys are `Ctrl+Option+R` (record), `Ctrl+Option+P` (play) and `Ctrl+Option+S` (stop), because F-keys control
  brightness and volume on a Mac. You can change them in *Settings → Keys*.
- Positions are measured from the window's corner including its title bar, so a macro recorded on Windows won't click
  in exactly the same places on a Mac. `Ctrl+C` also stays `Ctrl+C`; it doesn't become `Cmd+C`.
- Keys are recorded by their place on a US keyboard. On other layouts the steps list can show a different letter.

Settings and macros are in `~/Library/Application Support/GhostMacroRecorder/`.

### Where things are installed on Windows

Everything lives on your **C: drive** in the standard Windows locations:

| What | Location |
| --- | --- |
| App and all its libraries | `C:\Program Files\Ghost Macro Recorder\` |
| Your settings | `C:\Users\<you>\AppData\Roaming\GhostMacroRecorder\config.json` |
| Saved macros (default folder) | `C:\Users\<you>\AppData\Roaming\GhostMacroRecorder\macros\` |
| Start Menu shortcut | Start → *Ghost Macro Recorder* |

No Python, Node.js or anything else needs to be installed separately.

**Uninstall:** Windows *Settings → Apps → Installed apps → Ghost Macro Recorder → Uninstall*.
(Your settings and saved macros in `AppData` are kept, in case you reinstall.)

> [!NOTE]
> The installer isn't code-signed **yet** — we've applied for free signing from SignPath Foundation
> ([code signing policy](CODE_SIGNING_POLICY.md)). Until then:
> - **SmartScreen** may show *"Windows protected your PC"* → click **More info → Run anyway**.
> - **Smart App Control** blocks unsigned apps completely, with no override. On those PCs,
>   [run it from source](#run-from-source) for now.

## ▶ How to use

1. **Pick a target** — click the box after *Works in* and choose the app, or press **Pick window** and click it.
2. **Record** — press **Record** (or `F9`) and do your clicks and typing in that window. Press again to stop.
3. **Check the steps** — the bar and the step list show everything captured. Double-click a step to change it, or delete what you don't need.
4. **Choose how long to run** — click **1 time** next to the speed, then pick **A number of times** (`0` = forever) or **For a time** (e.g. `5m`).
5. **Play** — press **Play** (or `F10`), then go and do something else. `F12` stops everything instantly.

### Tips

- If an app ignores background clicks (some Chromium, UWP or game windows), switch **In background** to **Real mouse**.
- If *Settings → Shortcuts* says another app uses a key, click the suggestion next to it to switch to a free one.
- If the target app runs **as Administrator**, run Ghost Macro Recorder as Administrator too — Windows blocks
  normal apps from sending input to elevated ones.
- Turn on **Mouse movement** (*Settings → Recording*) only when you need hover/drag paths — it makes macros much bigger.

## 🔒 Privacy

Ghost Macro Recorder has **no analytics or telemetry**. Its only network request is an optional update check:
when it opens, and every few hours, it asks GitHub which version is newest (nothing about you or your macros is sent), and you
can switch it off in *Settings*. It only listens to
input **while you are recording**, and only writes macro files when you save them.

**Don't type passwords while recording.** Ghost skips standard Windows password boxes, Windows security prompts and
a few password managers, but it can't recognise password boxes on websites or in many other apps.
See [SECURITY.md](SECURITY.md) for details.

## Run from source

Requires **Python 3.10+**, **Node.js 22+** and **Windows 10/11** or **macOS 12+**.

```powershell
git clone <this-repo-url>
cd <repo-folder>
.\install_and_run.bat
```

`install_and_run.bat` creates a `.venv`, installs what Ghost needs (Electron is a few hundred MB) and starts the app. After that, `launch.bat` starts it directly.

On a Mac:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npm ci --prefix app
npm start --prefix app
```

The two permissions then go to the app you started it from, such as Terminal.

## Build the installer yourself

```powershell
winget install JRSoftware.InnoSetup   # one-time
.\build.ps1
```

`build.ps1` regenerates the icons, runs the tests, packages the engine with PyInstaller and the
app with Electron into `dist\GhostMacroRecorder\`, and builds `dist\GhostMacroRecorder-Setup.exe` with Inno Setup.

Pushing a tag such as `v1.0.0` to GitHub runs the same build in GitHub Actions and attaches the installer to a
new GitHub Release automatically.

On a Mac, `./build_mac.sh` makes the app and its `.dmg` in `dist/`.

## Project layout

```
app/main.js              the app: window, tray, notifications (Electron)
app/ui/                  what the window shows (HTML, CSS, JavaScript)
app/pack.mjs             puts the app folder together
main.py                  entry point of the engine, a program without a window
src/engine.py            what the engine does for the window
src/recorder.py          input capture
src/steps.py             shows clicks and keys as one step; edits steps
src/player.py            playback engine (repeat / timed runs)
src/backend.py           picks the Windows or Mac code below
src/win32_backend.py     Win32 background & foreground input
src/mac_backend.py       the same for macOS
src/hotkeys.py           global hotkeys
src/autostart.py         start with Windows
src/models.py            macro & settings data
installer/               Inno Setup installer script
scripts/generate_icon.py builds the app icons from assets/logo_source.png
scripts/make_readme_art.py draws the README banner and feature cards
tests/                   pytest suite
```

## Code signing, conduct and license

- [Code signing policy](CODE_SIGNING_POLICY.md) — what is signed, how releases are built, team roles and privacy.
- [Code of conduct](CODE_OF_CONDUCT.md)
- [MIT](LICENSE) © 2026 Ghost Macro Recorder
