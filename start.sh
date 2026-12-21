#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

HOST="${ALPHAREVIEW_HOST:-0.0.0.0}"
PORT="${ALPHAREVIEW_PORT:-8000}"

if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  echo "[AlphaReview] 首次启动，构建前端静态资源..."
  (cd "$ROOT_DIR/frontend" && pnpm build)
fi

LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo '')"
LOCAL_HOST="$(scutil --get LocalHostName 2>/dev/null || hostname -s)"

echo "[AlphaReview] 启动短线复盘服务:"
echo "  • 本机访问:   http://127.0.0.1:${PORT}"
if [ -n "$LAN_IP" ]; then
  echo "  • 局域网访问: http://${LAN_IP}:${PORT}"
fi
echo "  • 局域网域名: http://${LOCAL_HOST}.local:${PORT}"

PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3)"
fi
exec "$PYTHON_BIN" -m uvicorn backend.main:app --host "$HOST" --port "$PORT"
