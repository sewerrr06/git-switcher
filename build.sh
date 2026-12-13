#!/bin/sh
# Builds "Git Switcher.app" and installs it into ~/Applications.
set -e
cd "$(dirname "$0")"
APP="${1:-$HOME/Applications}/Git Switcher.app"
mkdir -p "$APP/Contents/MacOS"
swiftc -O -module-cache-path "${TMPDIR:-/tmp}/git-switcher-modules" \
    -o "$APP/Contents/MacOS/GitSwitcher" Sources/main.swift
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>local.git-switcher</string>
    <key>CFBundleName</key><string>Git Switcher</string>
    <key>CFBundleExecutable</key><string>GitSwitcher</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSUIElement</key><true/>
<key>NSAppleEventsUsageDescription</key><string>Визначення активної папки.</string>
<key>NSServices</key><array><dict><key>NSMenuItem</key><dict><key>default</key><string>Git Switcher — вибрати профіль</string></dict><key>NSMessage</key><string>selectFolder</string><key>NSPortName</key><string>GitSwitcher</string><key>NSSendTypes</key><array><string>public.file-url</string><string>NSFilenamesPboardType</string></array></dict></array>
</dict>
</plist>
EOF
mkdir -p "$APP/Contents/Resources"
cp Sources/engine.py "$APP/Contents/Resources/"
codesign --force --sign - "$APP"
echo "Installed: $APP"
