@echo off
setlocal
cd /d "%~dp0"
echo [1/3] uv sync...
uv sync --project .
if errorlevel 1 (
  echo uv sync 失败，请确认已安装 uv 且网络可用。
  pause
  exit /b 1
)
if not exist "web\dist\index.html" (
  echo [2/3] 前端未构建，执行 npm install + build...
  pushd web
  call npm install --no-audit --no-fund
  if errorlevel 1 (
    echo npm install 失败，请确认已安装 Node.js。
    popd
    pause
    exit /b 1
  )
  call npm run build
  if errorlevel 1 (
    echo 前端构建失败。
    popd
    pause
    exit /b 1
  )
  popd
) else (
  echo [2/3] 使用已有 web\dist
)
echo [3/3] 启动比赛包工坊：http://127.0.0.1:8765
uv run --project . python server.py %*
pause
