#!/usr/bin/env bash
set -euo pipefail

# One-click installer for AlphaReview Local CI/CD (Plan A: macOS launchd + LAN prod separation)
# - Clones clean production checkout next to dev repo (default: ../stock-review-prod)
# - Symlinks storage/ to dev repo's storage/ so 1.3GB SQLite DB & tokens are shared cleanly
# - Installs & starts:
#     1. com.alphareview.server (0.0.0.0:8000, KeepAlive=true, LAN accessible)
#     2. com.alphareview.cicd   (polls GitHub main every 60s, auto build/restart/rollback)

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

DEV_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PROD_DIR="${PROD_DIR:-$(dirname "$DEV_DIR")/stock-review-prod}"
REMOTE_URL="${REMOTE_URL:-$(git -C "$DEV_DIR" remote get-url origin)}"
BRANCH="${DEPLOY_BRANCH:-main}"
PORT="${ALPHAREVIEW_PORT:-8000}"
POLL_INTERVAL="${POLL_INTERVAL:-60}"

PLIST_DIR="$HOME/Library/LaunchAgents"
SERVER_LABEL="com.alphareview.server"
CICD_LABEL="com.alphareview.cicd"
SERVER_PLIST="$PLIST_DIR/${SERVER_LABEL}.plist"
CICD_PLIST="$PLIST_DIR/${CICD_LABEL}.plist"
LOG_DIR="$DEV_DIR/storage/logs"
USER_UID="$(id -u)"

mkdir -p "$PLIST_DIR" "$LOG_DIR" "$DEV_DIR/storage/deploy"

echo "=== [1/5] 准备本地生产部署目录: $PROD_DIR ==="
if [ ! -d "$PROD_DIR/.git" ]; then
  rm -rf "$PROD_DIR"
  git clone --branch "$BRANCH" "$REMOTE_URL" "$PROD_DIR"
else
  git -C "$PROD_DIR" fetch origin "$BRANCH" --quiet
  git -C "$PROD_DIR" checkout "$BRANCH" --quiet
  git -C "$PROD_DIR" pull --ff-only origin "$BRANCH"
fi

echo "=== [2/5] 软链接共享本地数据目录 storage/ (不复制 1.3GB 数据库) ==="
if [ ! -L "$PROD_DIR/storage" ]; then
  rm -rf "$PROD_DIR/storage"
  ln -s "$DEV_DIR/storage" "$PROD_DIR/storage"
fi
chmod +x "$PROD_DIR/start.sh" "$PROD_DIR/scripts/"*.sh

echo "=== [3/5] 初始化生产目录前端依赖与构建产物 ==="
(
  cd "$PROD_DIR/frontend"
  if [ ! -d node_modules ]; then
    pnpm install --frozen-lockfile
  fi
  pnpm build
)

# Record initial release manifest
CUR_SHA="$(git -C "$PROD_DIR" rev-parse HEAD)"
CUR_MSG="$(git -C "$PROD_DIR" log -1 --pretty='%s' HEAD)"
python3 - "$DEV_DIR/storage/deploy/current_release.json" "$CUR_SHA" "$BRANCH" "$CUR_MSG" <<'PYEOF'
import datetime, json, sys
path, sha, branch, msg = sys.argv[1:5]
with open(path, "w", encoding="utf-8") as f:
    json.dump({
        "commit": sha,
        "short_commit": sha[:7],
        "branch": branch,
        "message": msg,
        "deployed_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, f, ensure_ascii=False, indent=2)
PYEOF

echo "=== [4/5] 安装 macOS LaunchAgents (常驻服务 + 60s 自动 CI/CD) ==="
cat > "$SERVER_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${SERVER_LABEL}</string>
    <key>WorkingDirectory</key>
    <string>${PROD_DIR}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
        <key>ALPHAREVIEW_HOST</key>
        <string>0.0.0.0</string>
        <key>ALPHAREVIEW_PORT</key>
        <string>${PORT}</string>
    </dict>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${PROD_DIR}/start.sh</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ThrottleInterval</key>
    <integer>5</integer>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/server.out.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/server.err.log</string>
</dict>
</plist>
EOF

cat > "$CICD_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${CICD_LABEL}</string>
    <key>WorkingDirectory</key>
    <string>${PROD_DIR}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
        <key>DEPLOY_BRANCH</key>
        <string>${BRANCH}</string>
        <key>ALPHAREVIEW_PORT</key>
        <string>${PORT}</string>
        <key>SERVER_LABEL</key>
        <string>${SERVER_LABEL}</string>
    </dict>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>${PROD_DIR}/scripts/local_deploy.sh</string>
    </array>
    <key>StartInterval</key>
    <integer>${POLL_INTERVAL}</integer>
    <key>RunAtLoad</key>
    <false/>
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/cicd.launchd.out.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/cicd.launchd.err.log</string>
</dict>
</plist>
EOF

# Stop any previously loaded LaunchAgents or legacy manual uvicorn holding port 8000
launchctl bootout "gui/${USER_UID}/${SERVER_LABEL}" 2>/dev/null || launchctl unload "$SERVER_PLIST" 2>/dev/null || true
launchctl bootout "gui/${USER_UID}/${CICD_LABEL}" 2>/dev/null || launchctl unload "$CICD_PLIST" 2>/dev/null || true
pkill -f "uvicorn backend.main:app.*--port ${PORT}" 2>/dev/null || true
sleep 0.6

launchctl bootstrap "gui/${USER_UID}" "$SERVER_PLIST" 2>/dev/null || launchctl load "$SERVER_PLIST"
launchctl bootstrap "gui/${USER_UID}" "$CICD_PLIST" 2>/dev/null || launchctl load "$CICD_PLIST"

echo "=== [5/5] 健康检查与局域网地址确认 ==="
python3 - "$PORT" <<'PYEOF'
import json, sys, time, urllib.request
port = sys.argv[1]
url = f"http://127.0.0.1:{port}/api/system/health"
for _ in range(30):
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            if r.status == 200:
                print("✅ 服务探活成功:", r.read().decode("utf-8"))
                sys.exit(0)
    except Exception:
        pass
    time.sleep(0.5)
print("❌ 服务探活失败，请查看日志 storage/logs/server.err.log")
sys.exit(1)
PYEOF

LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo '')"
LOCAL_HOST="$(scutil --get LocalHostName 2>/dev/null || hostname -s)"

echo ""
echo "🎉 AlphaReview 本地 CI/CD 与局域网生产服务已全部安装就绪！"
echo "  • 生产目录:       ${PROD_DIR} (自动追踪 origin/${BRANCH})"
echo "  • 本机访问:       http://127.0.0.1:${PORT}"
if [ -n "$LAN_IP" ]; then
  echo "  • 同事局域网访问: http://${LAN_IP}:${PORT}"
fi
echo "  • 局域网固定域名: http://${LOCAL_HOST}.local:${PORT}"
echo "  • 变更检测频率:   每 ${POLL_INTERVAL} 秒自动检测 GitHub 推送"
echo "  • CI/CD 日志:     ${LOG_DIR}/cicd.log"
echo "  • 手动立即部署:   FORCE=1 ${PROD_DIR}/scripts/local_deploy.sh"
echo "  • 本地开发调试:   ${DEV_DIR}/scripts/dev.sh (前端 :5173 / 后端 :8001)"
