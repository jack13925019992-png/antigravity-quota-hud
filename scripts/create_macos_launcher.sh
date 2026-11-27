#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJ_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PYTHON_BIN="$PROJ_DIR/.venv/bin/python3"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

if [ ! -f "$PROJ_DIR/assets/app_icon.icns" ]; then
  QT_QPA_PLATFORM=offscreen "$PYTHON_BIN" "$SCRIPT_DIR/generate_icons.py" || true
fi

APP_DIR="$HOME/Applications/Antigravity Quota HUD.app"
CONTENTS="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"

mkdir -p "$MACOS_DIR" "$RES_DIR"

if [ -f "$PROJ_DIR/assets/app_icon.icns" ]; then
  cp "$PROJ_DIR/assets/app_icon.icns" "$RES_DIR/app_icon.icns"
fi

cat > "$MACOS_DIR/AntigravityQuotaHUD" <<EOF
#!/usr/bin/env bash
exec "$PYTHON_BIN" "$PROJ_DIR/run_hud.py" >/dev/null 2>&1 &
EOF
chmod +x "$MACOS_DIR/AntigravityQuotaHUD"

cat > "$CONTENTS/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>Antigravity Quota HUD</string>
  <key>CFBundleDisplayName</key>
  <string>Antigravity Quota HUD</string>
  <key>CFBundleIdentifier</key>
  <string>com.antigravity.quotahud.launcher</string>
  <key>CFBundleVersion</key>
  <string>1.0.1</string>
  <key>CFBundleExecutable</key>
  <string>AntigravityQuotaHUD</string>
  <key>CFBundleIconFile</key>
  <string>app_icon.icns</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

echo "Created macOS launcher app: $APP_DIR"
