#!/usr/bin/env bash
set -euo pipefail

# Install a native macOS LaunchAgent that runs every Sunday at 20:00
# (and automatically catches up on Mac wake if asleep at 20:00!)
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/com.alphareview.weekly-zt-sync.plist"
LOG_DIR="$PROJECT_DIR/storage/logs"
PYTHON_BIN="$(which python3)"

mkdir -p "$PLIST_DIR" "$LOG_DIR"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.alphareview.weekly-zt-sync</string>
    <key>WorkingDirectory</key>
    <string>${PROJECT_DIR}</string>
    <key>ProgramArguments</key>
    <array>
        <string>${PYTHON_BIN}</string>
        <string>-m</string>
        <string>backend.ingestion.weekly_zt_share</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key>
        <integer>0</integer>
        <key>Hour</key>
        <integer>20</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/weekly_zt_sync.out.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/weekly_zt_sync.err.log</string>
    <key>RunAtLoad</key>
    <false/>
</dict>
</plist>
EOF

launchctl unload "$PLIST_PATH" 2>/dev/null || true
launchctl load "$PLIST_PATH"
echo "✅ 已安装 macOS 系统级定时任务: $PLIST_PATH"
echo "   执行时间: 每周日 20:00（休眠唤醒后自动补跑）"
echo "   日志路径: $LOG_DIR/weekly_zt_sync.out.log"
echo "   如需立即手动试跑: cd $PROJECT_DIR && $PYTHON_BIN -m backend.ingestion.weekly_zt_share"
