#!/usr/bin/env bash
set -euo pipefail

PLIST_DIR="$HOME/Library/LaunchAgents"
USER_UID="$(id -u)"

for label in com.alphareview.cicd com.alphareview.server; do
  plist="$PLIST_DIR/${label}.plist"
  launchctl bootout "gui/${USER_UID}/${label}" 2>/dev/null || launchctl unload "$plist" 2>/dev/null || true
  rm -f "$plist"
  echo "✅ 已停止并卸载 ${label}"
done

echo "提示：本地生产目录 (stock-review-prod) 与共享数据目录 (storage/) 均已保留，如需彻底清理可手动删除 stock-review-prod（注意先确认不会误删软链指向的目标）。"
