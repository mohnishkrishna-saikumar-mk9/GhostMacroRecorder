#!/bin/bash
# Build the Mac app and its disk image. Run it on a Mac, from this folder, with the requirements installed.
set -euo pipefail
cd "$(dirname "$0")"

kind=Intel
[ "$(uname -m)" = arm64 ] && kind=AppleSilicon
app="dist/Ghost Macro Recorder.app"
dmg="dist/GhostMacroRecorder-Mac-$kind.dmg"

python -m PyInstaller --clean --noconfirm GhostEngine.spec
python -c 'from PIL import Image; Image.open("assets/icon_1024.png").save("dist/app.icns")'
npm ci --prefix app
node app/pack.mjs
codesign --force --deep --sign - "$app"
codesign --verify --deep --strict "$app"

stage=$(mktemp -d)
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
rm -f "$dmg"
hdiutil create -volname "Ghost Macro Recorder" -srcfolder "$stage" -format UDZO -ov "$dmg"
echo "Built $dmg"
