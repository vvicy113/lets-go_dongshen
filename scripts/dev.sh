#!/usr/bin/env bash
set -euo pipefail

# Local Development Launcher (isolated from Production :8000!)
# - Backend hot-reload on :8001 (scheduler disabled so it won't collide with prod)
# - Frontend Vite HMR on :5173 (proxying /api and /ws -> :8001)
ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

DEV_API_PORT="${DEV_API_PORT:-8001}"
DEV_WEB_PORT="${DEV_WEB_PORT:-5173}"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo '')"

cleanup() {
  echo ""
  echo "[AlphaReview Dev] 正在停止本地开发进程..."
  [ -n "${BACKEND_PID:-}" ] && kill "$BACKEND_PID" 2>/dev/null || true
  [ -n "${FRONTEND_PID:-}" ] && kill "$FRONTEND_PID" 2>/dev/null || true
  exit 0
}
trap cleanup INT TERM EXIT

echo "[AlphaReview Dev] 启动开发模式（不影响 8000 端口局域网生产服务）"
echo "  • 前端开发页 (热更新): http://127.0.0.1:${DEV_WEB_PORT}"
if [ -n "$LAN_IP" ]; then
  echo "  • 局域网开发预览:      http://${LAN_IP}:${DEV_WEB_PORT}"
fi
echo "  • 后端 API (热重载):   http://127.0.0.1:${DEV_API_PORT} (定时任务已自动禁用)"
echo ""

ALPHAREVIEW_DISABLE_SCHEDULER=1 python3 -m uvicorn backend.main:app \
  --host 0.0.0.0 --port "$DEV_API_PORT" --reload &
BACKEND_PID=$!

(
  cd "$ROOT_DIR/frontend"
  VITE_API_TARGET="http://127.0.0.1:${DEV_API_PORT}" VITE_PORT="$DEV_WEB_PORT" pnpm dev
) &
FRONTEND_PID=$!

wait
