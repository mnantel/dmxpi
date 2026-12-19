#!/bin/sh
# Captures the App Store screenshots into ios/screenshots/ from the iOS simulator, using the
# app's demo mode (launch argument -demo, see the end of pi/dmxpi/web/index.html).
#   tools/screenshots.sh ["simulator name"]      default: iPhone 17 Pro Max (1320 x 2868)
set -eu
cd "$(dirname "$0")/.."
NAME=${1:-iPhone 17 Pro Max}
ID=com.wtfisthismat.dmxpi
DEV=$(xcrun simctl list devices available | grep -F "$NAME (" | head -n 1 | sed -E 's/.*\(([0-9A-F-]{36})\).*/\1/')
[ -n "$DEV" ] || { echo "no simulator called $NAME"; exit 1; }
DD=${TMPDIR:-/tmp}/dmxpi-shots
python3 tools/build.py >/dev/null
xcodebuild -project ios/DMXPi.xcodeproj -scheme DMXPi -sdk iphonesimulator -configuration Debug \
  -derivedDataPath "$DD" build CODE_SIGNING_ALLOWED=NO 2>&1 | grep -E '^\*\* BUILD|: error:'
xcrun simctl boot "$DEV" 2>/dev/null || true
xcrun simctl bootstatus "$DEV" >/dev/null
xcrun simctl status_bar "$DEV" override --time "9:41" --batteryState charged --batteryLevel 100 \
  --wifiBars 3 --cellularBars 4 --dataNetwork wifi
xcrun simctl install "$DEV" "$DD/Build/Products/Debug-iphonesimulator/DMXPi.app"
mkdir -p ios/screenshots
shot() {   # shot <file> <demo argument>
  xcrun simctl terminate "$DEV" "$ID" >/dev/null 2>&1 || true
  xcrun simctl launch "$DEV" "$ID" -demo "$2" >/dev/null
  sleep 6
  xcrun simctl io "$DEV" screenshot "ios/screenshots/$1.png" >/dev/null 2>&1
  echo "ios/screenshots/$1.png"
}
shot 1-colour  "color,rainbow"
shot 2-scenes  "scenes,ocean"
shot 3-library "scenes,aurora,library"
shot 4-fog     "color,brew,,fog"
shot 5-setup   "setup,sunset"
xcrun simctl terminate "$DEV" "$ID" >/dev/null 2>&1 || true
xcrun simctl status_bar "$DEV" clear
xcrun simctl shutdown "$DEV"
