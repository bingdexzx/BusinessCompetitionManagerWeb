#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f web/dist/index.html ]; then
  echo "[1/2] 前端未构建，执行 npm install + build..."
  (cd web && npm install --no-audit --no-fund && npm run build)
else
  echo "[1/2] 使用已有 web/dist"
fi

echo "[2/2] uv sync + 启动..."
uv sync --project .
exec uv run --project . python server.py "$@"
