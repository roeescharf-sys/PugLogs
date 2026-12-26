#!/bin/bash
# Makes /Applications/PugLogs.app: the PugLogs app from this source folder (what companion/run.sh
# starts), opened from the Dock, Launchpad or Spotlight without a Terminal window. It runs the code
# in this folder with the app's Python environment (companion/.venv), so code changes need no
# rebuild. Run this again if the folder moves or that Python is replaced by a newer version.
# The app's output goes to ~/.config/puglogs/puglogs.log (the session before: puglogs.previous.log),
# like the packaged app's, so error reports include it. Needs Xcode or its Command Line Tools.
#
#   bash tools/make_mac_app.sh          make (or remake) /Applications/PugLogs.app
#   bash tools/make_mac_app.sh --dock   the same, and keep it in the Dock
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPANION="$ROOT/companion"
APP="/Applications/PugLogs.app"
ID="io.github.roeescharf-sys.puglogs.source"

if [ ! -x "$COMPANION/.venv/bin/python" ]; then
	echo "No Python environment in $COMPANION/.venv yet: run companion/run.sh once first." >&2
	exit 1
fi
# The Python the environment was made from (its library runs the app inside PugLogs.app).
BASE="$(dirname "$(sed -n 's/^home = //p' "$COMPANION/.venv/pyvenv.cfg")")"
VERSION="$(sed -n 's/^version = \([0-9]*\.[0-9]*\).*/\1/p' "$COMPANION/.venv/pyvenv.cfg")"
CONFIG="$BASE/bin/python$VERSION-config"
if [ ! -x "$CONFIG" ] || [ ! -f "$BASE/lib/libpython$VERSION.dylib" ]; then
	echo "Python $VERSION in $BASE has no library to build the app with ($CONFIG)." >&2
	exit 1
fi
# Never replace another PugLogs.app (the packaged download): only the one this script made.
if [ -e "$APP" ] && [ "$(defaults read "$APP/Contents/Info" CFBundleIdentifier 2>/dev/null)" != "$ID" ]; then
	echo "$APP is another PugLogs app (the download?). Move it away first." >&2
	exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
BUNDLE="$WORK/PugLogs.app"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources" "$WORK/PugLogs.iconset"

# The icon: the PugLogs logo in every size macOS uses.
for size in 16 32 128 256 512; do
	sips -z "$size" "$size" "$ROOT/docs/images/logo.png" --out "$WORK/PugLogs.iconset/icon_${size}x${size}.png" >/dev/null
	sips -z $((size * 2)) $((size * 2)) "$ROOT/docs/images/logo.png" \
		--out "$WORK/PugLogs.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$WORK/PugLogs.iconset" -o "$BUNDLE/Contents/Resources/PugLogs.icns"

cat > "$BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDevelopmentRegion</key><string>en</string>
	<key>CFBundleDisplayName</key><string>PugLogs</string>
	<key>CFBundleExecutable</key><string>PugLogs</string>
	<key>CFBundleIconFile</key><string>PugLogs</string>
	<key>CFBundleIdentifier</key><string>$ID</string>
	<key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
	<key>CFBundleName</key><string>PugLogs</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

# The program: Python inside the app runs companion/app.py (tools/mac_launcher.c). A script would
# show up as bash, and macOS refuses it the Desktop folder without asking.
# shellcheck disable=SC2046
clang -O2 $("$CONFIG" --cflags) -Wno-unused-command-line-argument -DCOMPANION="\"$COMPANION\"" \
	"$ROOT/tools/mac_launcher.c" -o "$BUNDLE/Contents/MacOS/PugLogs" \
	-L"$BASE/lib" -lpython"$VERSION" -Wl,-rpath,"$BASE/lib"
codesign --force --sign - "$BUNDLE"  # signed on this Mac only: enough for it to ask for folder access

rm -rf "$APP"
mv "$BUNDLE" "$APP"
touch "$APP"  # Finder and the Dock pick up the new icon
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
if [ -x "$LSREGISTER" ]; then
	"$LSREGISTER" -f "$APP"
fi
echo "Made $APP (runs $COMPANION/app.py)"

if [ "${1:-}" = "--dock" ]; then
	if defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "$APP"; then
		echo "PugLogs is already in the Dock"
	else
		defaults write com.apple.dock persistent-apps -array-add \
			"<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>$APP</string><key>_CFURLStringType</key><integer>0</integer></dict></dict></dict>"
		killall Dock
		echo "Added PugLogs to the Dock"
	fi
fi
