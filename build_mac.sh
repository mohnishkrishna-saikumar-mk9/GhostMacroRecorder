#!/bin/bash
# Build the Mac app and its disk image. Run it on a Mac, from this folder, with the requirements installed.
set -euo pipefail
cd "$(dirname "$0")"

kind=Intel
[ "$(uname -m)" = arm64 ] && kind=AppleSilicon
app="dist/Ghost Macro Recorder.app"
dmg="dist/GhostMacroRecorder-Mac-$kind.dmg"

python -m PyInstaller --clean --noconfirm GhostMacroRecorder-mac.spec
codesign --verify --deep --strict "$app"

stage=$(mktemp -d)
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
rm -f "$dmg"
hdiutil create -volname "Ghost Macro Recorder" -srcfolder "$stage" -format UDZO -ov "$dmg"
echo "Built $dmg"
