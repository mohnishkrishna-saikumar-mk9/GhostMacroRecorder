// Puts Electron, the window and the engine (dist/engine, made by GhostEngine.spec) together:
// dist/GhostMacroRecorder/ on Windows, "dist/Ghost Macro Recorder.app" on a Mac.
import { packager } from "@electron/packager";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..");
const dist = path.resolve(process.argv[2] || path.join(root, "dist"));
const mac = process.platform === "darwin";
const version = fs.readFileSync(path.join(root, "src", "app_paths.py"), "utf8").match(/^APP_VERSION = "(.*)"/m)[1];
if (!fs.existsSync(path.join(dist, "engine"))) throw new Error("Build the engine first: pyinstaller GhostEngine.spec");

const [made] = await packager({
  dir: import.meta.dirname,
  out: path.join(dist, "packed"),
  overwrite: true,
  asar: true,
  name: "Ghost Macro Recorder",
  executableName: "GhostMacroRecorder",
  appVersion: version,
  appCopyright: "Ghost Macro Recorder",
  appBundleId: "GhostMacroRecorder.Desktop",
  appCategoryType: "public.app-category.utilities",
  icon: mac ? path.join(dist, "app.icns") : path.join(root, "assets", "app.ico"),
  win32metadata: { CompanyName: "Ghost Macro Recorder", FileDescription: "Ghost Macro Recorder" },
  ignore: [/^\/node_modules($|\/)/, /^\/pack\.mjs$/, /^\/package-lock\.json$/],
});

const from = mac ? path.join(made, "Ghost Macro Recorder.app") : made;
const to = path.join(dist, mac ? "Ghost Macro Recorder.app" : "GhostMacroRecorder");
fs.rmSync(to, { recursive: true, force: true });
fs.renameSync(from, to);
// Not with the packager's extraResource: that turns the links inside the Mac engine into links to this computer
fs.cpSync(path.join(dist, "engine"), path.join(to, mac ? "Contents/Resources/engine" : "resources/engine"), { recursive: true, verbatimSymlinks: true });
if (!mac) {
  // Ghost is in English only: leave out the browser's other languages (about 40 MB)
  const locales = path.join(to, "locales");
  for (const file of fs.readdirSync(locales)) if (file !== "en-US.pak") fs.rmSync(path.join(locales, file));
}
fs.rmSync(path.join(dist, "packed"), { recursive: true, force: true });
console.log(`Built ${to} (${version})`);
