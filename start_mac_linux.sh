#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -f "frontend/dist/index.html" ]; then
  echo "[1/2] 正在构建前端界面..."
  (cd frontend && npm install && npm run build)
fi

echo "[2/2] 正在启动 AIGC服饰电商工作台 (支持本机与局域网 Web + MCP 调用)..."
export WORKBENCH_HOST="${WORKBENCH_HOST:-0.0.0.0}"
export WORKBENCH_PORT="${WORKBENCH_PORT:-8765}"

if command -v uv >/dev/null 2>&1; then
  exec uv run --python 3.12 python -m backend.main
else
  exec python3 -m backend.main
fi
