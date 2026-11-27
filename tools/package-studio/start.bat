@echo off
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
  echo [错误] 没有找到 uv。
  echo 请先安装 uv：https://docs.astral.sh/uv/
  echo 安装后重新打开命令行，确认 `uv --version` 可用。
  pause
  exit /b 1
)

echo [1/3] uv sync...
uv sync --project .
if errorlevel 1 (
  echo uv sync 失败，请检查网络或 uv.lock 是否完整。
  pause
  exit /b 1
)

if not exist "web\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [错误] 前端未构建，且没有找到 npm。请先安装 Node.js。
    pause
    exit /b 1
  )
  echo [2/3] 前端未构建，执行 npm install + build...
  pushd web
  call npm install --no-audit --no-fund
  if errorlevel 1 (
    echo npm install 失败。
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
set "CODE=%ERRORLEVEL%"
echo.
echo 服务已退出（code=%CODE%），按任意键关闭窗口。
pause
exit /b %CODE%
