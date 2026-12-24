#!/bin/bash
set -euo pipefail
export COPYFILE_DISABLE=1
: "${WORK:?Use an absolute scratch directory}" "${MODEL:?Provide the model folder}" "${RUNTIME:?Provide the verified runtime folder}"
base="$(cd "$(dirname "$0")" && pwd)"
mode="${1:-release}"
app="${2:?Specify a fresh absolute .app path}"
[[ "$app" == /*.app && ! -e "$app" ]] || { echo 'Choose a new .app destination' >&2; exit 1; }
[[ "$mode" == release || "$mode" == qa ]] || exit 2
cd "$base"
src=Mac
build="$WORK/ModuleCache/AppBuild"
res="$app/Contents/Resources"
mkdir -p "$build" "$app/Contents/MacOS" "$res/Core/evaluation/first" "$res/Core/static" "$res/Model"
cp "$src/Info.plist" "$app/Contents/"
flags=(-swift-version 5 -target arm64-apple-macosx15.0 -module-cache-path "$build")
files=(Mac/main.swift Mac/CoreClient.swift Mac/Quick.swift Mac/Bridge.swift)
if [[ "$mode" == qa ]]; then
    flags+=(-D QA)
    files+=(Mac/QA.swift)
    /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier ai.openintp.desktop.qa" "$app/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Delete :CFBundleURLTypes" "$app/Contents/Info.plist"
else
    flags+=(-O)
fi
/usr/bin/swiftc "${flags[@]}" "${files[@]}" -o "$app/Contents/MacOS/openINTP"
if [[ -z "${ICON:-}" ]]; then
    /usr/bin/swiftc -module-cache-path "$build" Mac/Icon.swift -o "$WORK/draw-icon"
    "$WORK/draw-icon" "$WORK/AppIcon.iconset"
    ICON="$WORK/AppIcon.icns"
    /usr/bin/iconutil -c icns -o "$ICON" "$WORK/AppIcon.iconset"
fi
cp "$ICON" "$res/AppIcon.icns"
cp NOTICE.txt LICENSE-Apache-2.0.txt Model.sha256 "$res/"
cp Core/{brain,bridge,desktop,engine,experiments,lab,research,router,selfstudy}.py "$res/Core/"
cp Core/static/{app.css,app.js,index.html} "$res/Core/static/"
cp Core/evaluation/{events,gold,questions}.json "$res/Core/evaluation/"
cp Core/evaluation/first/runs.jsonl "$res/Core/evaluation/first/"
/usr/bin/ditto --noextattr --noqtn --norsrc "$RUNTIME" "$res/runtime"
for file in config.json model.safetensors tokenizer.json; do
    cp -X "$MODEL/$file" "$res/Model/$file"
done
chmod 644 "$res"/Model/*
(cd "$res/Model" && shasum -a 256 -c ../Model.sha256)
plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
du -sh "$app"
