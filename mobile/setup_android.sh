#!/usr/bin/env bash
# One-time setup: generates the Android project files around lib/ and allows plain-HTTP
# calls to your local backend in debug builds only (release builds stay HTTPS-only).
set -euo pipefail
cd "$(dirname "$0")"

flutter create --platforms=android --org com.travelassistant --project-name travel_assistant .
rm -f test/widget_test.dart  # template counter test; not used by this app
flutter pub get

DEBUG_MANIFEST="android/app/src/debug/AndroidManifest.xml"
if ! grep -q usesCleartextTraffic "$DEBUG_MANIFEST"; then
  perl -0pi -e 's#</manifest>#    <application android:usesCleartextTraffic="true" />\n</manifest>#' "$DEBUG_MANIFEST"
fi
echo "Android project ready. Connect your phone and run: adb reverse tcp:8000 tcp:8000 && flutter run"
