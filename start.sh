#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"

if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  echo "[AlphaReview] 首次启动，构建前端静态资源..."
  (cd "$ROOT_DIR/frontend" && pnpm build)
fi

echo "[AlphaReview] 启动本地短线复盘服务: http://127.0.0.1:8000"
exec python3 -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
