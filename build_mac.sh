#!/bin/bash
# Builds dist/Artist-Database.dmg (for colleagues) and dist/Artist-Database.zip (for the auto-updater).
# Usage: ./build_mac.sh        (release.sh calls this for you)
set -euo pipefail
cd "$(dirname "$0")"

NAME="Artist Database"
VERSION=$(venv/bin/python -c "from artistdb.version import VERSION; print(VERSION)")
venv/bin/pip install -q -r requirements.txt pyinstaller pywebview

rm -rf build dist
# Never ship a browser inside the app (the app downloads Chromium on first start)
rm -rf "$(venv/bin/python -c "import playwright, os; print(os.path.dirname(playwright.__file__))")/driver/package/.local-browsers"
venv/bin/python packaging/make_icon.py   # app icon from packaging/icon-source.png
venv/bin/pyinstaller --noconfirm --clean --workpath build/work --windowed --log-level WARN \
  --name "$NAME" \
  --icon packaging/icon.icns \
  --osx-bundle-identifier org.artistdatabase.app \
  --add-data "templates:templates" \
  --add-data "static:static" \
  --add-data "artistdb/repository/apps_script.gs:artistdb/repository" \
  --hidden-import pillow_heif \
  desktop.py

APP="dist/$NAME.app"
PLIST="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PLIST" 2>/dev/null || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" "$PLIST" 2>/dev/null || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $VERSION" "$PLIST"
codesign --force --deep --sign - "$APP"                                      # ad-hoc signature (required on Apple Silicon)

ditto -c -k --keepParent "$APP" dist/Artist-Database.zip

STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "$NAME" -srcfolder "$STAGE" -ov -format UDZO dist/Artist-Database.dmg
rm -rf "$STAGE"

echo "Built version $VERSION:"
ls -lh dist/Artist-Database.dmg dist/Artist-Database.zip
