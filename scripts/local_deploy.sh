#!/usr/bin/env bash
set -euo pipefail

# AlphaReview Local CI/CD Pipeline (macOS launchd-friendly)
# Detects new commits on origin/<BRANCH>, runs diff-aware CI checks & build,
# restarts the launchd server cleanly, verifies /api/system/health, and auto-rolls back on failure.
# NEVER touches storage/ (1.3GB SQLite DB, tokens, minute lake).

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BRANCH="${DEPLOY_BRANCH:-main}"
PORT="${ALPHAREVIEW_PORT:-8000}"
SERVER_LABEL="${SERVER_LABEL:-com.alphareview.server}"
ALLOW_INTRADAY="${ALLOW_INTRADAY_DEPLOY:-0}"
FORCE="${FORCE:-0}"

DEPLOY_DIR="$ROOT_DIR/storage/deploy"
LOG_DIR="$ROOT_DIR/storage/logs"
LOG_FILE="$LOG_DIR/cicd.log"
LOCK_DIR="$DEPLOY_DIR/.lock"
RELEASE_FILE="$DEPLOY_DIR/current_release.json"

mkdir -p "$DEPLOY_DIR" "$LOG_DIR"

log() {
  local ts
  ts="$(date '+%Y-%m-%d %H:%M:%S')"
  printf '[%s] %s\n' "$ts" "$*" | tee -a "$LOG_FILE"
}

notify_mac() {
  local title="$1"
  local body="$2"
  osascript -e "display notification \"${body//\"/\\\"}\" with title \"${title//\"/\\\"}\"" 2>/dev/null || true
}

# 1. Single-instance atomic lock (with stale PID recovery)
acquire_lock() {
  if mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "$$" > "$LOCK_DIR/pid"
    return 0
  fi
  if [ -f "$LOCK_DIR/pid" ]; then
    local old_pid
    old_pid="$(cat "$LOCK_DIR/pid" 2>/dev/null || echo '')"
    if [ -n "$old_pid" ] && ! kill -0 "$old_pid" 2>/dev/null; then
      rm -rf "$LOCK_DIR"
      if mkdir "$LOCK_DIR" 2>/dev/null; then
        echo "$$" > "$LOCK_DIR/pid"
        return 0
      fi
    fi
  fi
  exit 0
}

release_lock() {
  rm -rf "$LOCK_DIR" 2>/dev/null || true
}
acquire_lock
trap release_lock EXIT

cd "$ROOT_DIR"

# 2. Fetch remote & check if there are new commits
if ! git fetch origin "$BRANCH" --quiet 2>>"$LOG_FILE"; then
  log "WARN: git fetch origin $BRANCH 失败（网络波动或凭据未就绪），下次轮询重试"
  exit 0
fi

OLD_SHA="$(git rev-parse HEAD)"
NEW_SHA="$(git rev-parse "origin/$BRANCH")"

if [ "$OLD_SHA" = "$NEW_SHA" ] && [ "$FORCE" != "1" ]; then
  # Fast silent exit when nothing changed (keeps cicd.log clean)
  exit 0
fi

# 3. Refuse to deploy on dirty working tree
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  log "ERROR: 检测到部署目录存在未提交修改，已跳过自动部署以防覆盖代码！"
  notify_mac "AlphaReview CI/CD 跳过" "部署目录存在未提交改动，请检查"
  exit 1
fi

# 4. A-share intraday trading-hours protection (Mon-Fri 09:15-11:30 & 13:00-15:05)
if [ "$FORCE" != "1" ] && [ "$ALLOW_INTRADAY" != "1" ]; then
  DOW="$(date '+%u')"   # 1=Mon .. 7=Sun
  HHMM="$((10#$(date '+%H%M')))"
  if [ "$DOW" -le 5 ]; then
    if { [ "$HHMM" -ge 915 ] && [ "$HHMM" -le 1130 ]; } || { [ "$HHMM" -ge 1300 ] && [ "$HHMM" -le 1505 ]; }; then
      log "DEFER: 检测到新版本 ${NEW_SHA:0:7}，当前处于 A 股交易时段 ($HHMM)，已暂缓重启待休市自动部署（可加 FORCE=1 强制发布）"
      exit 0
    fi
  fi
fi

COMMIT_MSG="$(git log -1 --pretty='%s' "$NEW_SHA")"
log "============================================================"
log "🚀 开始部署: ${OLD_SHA:0:7} -> ${NEW_SHA:0:7} ($COMMIT_MSG)"

CHANGED_FILES="$(git diff --name-only "$OLD_SHA" "$NEW_SHA" || true)"
NEED_PY_DEPS=0
NEED_BE_CHECK=0
NEED_FE_INSTALL=0
NEED_FE_BUILD=0

echo "$CHANGED_FILES" | grep -qE '^requirements\.txt$' && NEED_PY_DEPS=1 || true
echo "$CHANGED_FILES" | grep -qE '^backend/' && NEED_BE_CHECK=1 || true
echo "$CHANGED_FILES" | grep -qE '^frontend/(package\.json|pnpm-lock\.yaml|pnpm-workspace\.yaml)$' && NEED_FE_INSTALL=1 || true
echo "$CHANGED_FILES" | grep -qE '^frontend/' && NEED_FE_BUILD=1 || true
[ ! -d "$ROOT_DIR/frontend/dist" ] && NEED_FE_BUILD=1 || true
if [ "$FORCE" = "1" ] && [ "$OLD_SHA" = "$NEW_SHA" ]; then
  NEED_BE_CHECK=1
  NEED_FE_BUILD=1
fi

# Backup previous frontend dist for instant rollback
DIST_BAK="$DEPLOY_DIR/dist.prev"
if [ "$NEED_FE_BUILD" = "1" ] && [ -d "$ROOT_DIR/frontend/dist" ]; then
  rm -rf "$DIST_BAK"
  cp -R "$ROOT_DIR/frontend/dist" "$DIST_BAK"
fi

restart_server() {
  local uid
  uid="$(id -u)"
  # Guard against macOS dual-bind shadowing: a stray process bound specifically to
  # 127.0.0.1:$PORT takes precedence over launchd's 0.0.0.0:$PORT and causes
  # stale-backend / 404 mismatches. Clean up any orphaned 127.0.0.1:$PORT uvicorn first.
  local stray_pids
  stray_pids="$(lsof -nP -iTCP@127.0.0.1:"${PORT}" -sTCP:LISTEN -t 2>/dev/null || true)"
  if [ -n "$stray_pids" ]; then
    for spid in $stray_pids; do
      local scmd
      scmd="$(ps -o command= -p "$spid" 2>/dev/null || true)"
      if echo "$scmd" | grep -q "uvicorn.*backend\.main:app"; then
        log "WARN: 发现残留的 127.0.0.1:${PORT} uvicorn 进程 (PID ${spid}) 抢占本地回环端口，自动清理..."
        kill "$spid" 2>/dev/null || true
      fi
    done
    sleep 0.5
  fi
  if launchctl print "gui/${uid}/${SERVER_LABEL}" >/dev/null 2>&1; then
    launchctl kickstart -k "gui/${uid}/${SERVER_LABEL}"
  else
    local plist="$HOME/Library/LaunchAgents/${SERVER_LABEL}.plist"
    if [ -f "$plist" ]; then
      launchctl bootstrap "gui/${uid}" "$plist" 2>/dev/null || launchctl load "$plist"
    else
      log "WARN: 未找到 LaunchAgent ${SERVER_LABEL}，跳过重启"
      return 1
    fi
  fi
}

health_check() {
  python3 - "$PORT" <<'PYEOF'
import json, sys, time, urllib.request

port = sys.argv[1]
url = f"http://127.0.0.1:{port}/api/system/health"
for _ in range(30):
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            if r.status == 200:
                data = json.loads(r.read().decode("utf-8"))
                if data.get("status") == "ok":
                    sys.exit(0)
    except Exception:
        pass
    time.sleep(0.5)
sys.exit(1)
PYEOF
}

rollback() {
  local reason="$1"
  log "❌ 部署失败 ($reason)，正在回滚至 ${OLD_SHA:0:7} ..."
  git reset --hard "$OLD_SHA" >>"$LOG_FILE" 2>&1 || true
  if [ -d "$DIST_BAK" ]; then
    rm -rf "$ROOT_DIR/frontend/dist"
    mv "$DIST_BAK" "$ROOT_DIR/frontend/dist"
  fi
  restart_server >>"$LOG_FILE" 2>&1 || true
  notify_mac "AlphaReview 部署失败已回滚" "原因: ${reason}，已恢复 ${OLD_SHA:0:7}"
  exit 1
}

# 5. Fast-forward pull new code
if ! git pull --ff-only origin "$BRANCH" >>"$LOG_FILE" 2>&1; then
  rollback "git pull --ff-only 失败"
fi

# 6. Diff-aware CI checks & build
if [ "$NEED_PY_DEPS" = "1" ] && [ -f "$ROOT_DIR/requirements.txt" ]; then
  log "📦 检测到 requirements.txt 变更，更新 Python 依赖..."
  python3 -m pip install -q -r "$ROOT_DIR/requirements.txt" >>"$LOG_FILE" 2>&1 || rollback "pip install 失败"
fi

if [ "$NEED_BE_CHECK" = "1" ]; then
  log "🐍 后端语法与路由加载冒烟校验..."
  python3 -m compileall -q "$ROOT_DIR/backend" >>"$LOG_FILE" 2>&1 || rollback "Python 语法检查失败"
  ALPHAREVIEW_DISABLE_SCHEDULER=1 python3 -c "from backend.main import app; assert len(app.routes) > 10, 'routes too few'; print('routes ok:', len(app.routes))" >>"$LOG_FILE" 2>&1 || rollback "FastAPI 应用导入校验失败"
fi

if [ "$NEED_FE_INSTALL" = "1" ]; then
  log "📦 检测到前端依赖变更，执行 pnpm install..."
  (cd "$ROOT_DIR/frontend" && pnpm install --frozen-lockfile) >>"$LOG_FILE" 2>&1 || rollback "pnpm install 失败"
fi

if [ "$NEED_FE_BUILD" = "1" ]; then
  log "⚡ 构建前端静态资源 (tsc + vite build)..."
  (cd "$ROOT_DIR/frontend" && pnpm build) >>"$LOG_FILE" 2>&1 || rollback "前端 pnpm build 失败"
else
  log "⏭️  前端源码未变更，跳过 pnpm build"
fi

# 7. Write release metadata BEFORE restart so /api/system/health reports the new SHA
python3 - "$RELEASE_FILE" "$NEW_SHA" "$BRANCH" "$COMMIT_MSG" <<'PYEOF'
import datetime, json, sys
path, sha, branch, msg = sys.argv[1:5]
payload = {
    "commit": sha,
    "short_commit": sha[:7],
    "branch": branch,
    "message": msg,
    "deployed_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(payload, f, ensure_ascii=False, indent=2)
PYEOF

log "🔄 平滑重启本地生产服务 (${SERVER_LABEL})..."
restart_server >>"$LOG_FILE" 2>&1 || rollback "服务重启命令失败"

log "🩺 执行发布后健康检查 (http://127.0.0.1:${PORT}/api/system/health)..."
if ! health_check; then
  rollback "服务健康检查超时未通过"
fi

rm -rf "$DIST_BAK"
log "✅ 部署成功！当前运行版本: ${NEW_SHA:0:7} ($COMMIT_MSG)"
notify_mac "AlphaReview 部署成功" "已更新至 ${NEW_SHA:0:7}: ${COMMIT_MSG}"
