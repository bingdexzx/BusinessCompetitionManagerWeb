@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uv was not found.
  echo Install uv first: https://docs.astral.sh/uv/
  echo Then reopen the terminal and check: uv --version
  pause
  exit /b 1
)

echo [1/3] uv sync...
uv sync --project .
if errorlevel 1 (
  echo uv sync failed. Check network or uv.lock.
  pause
  exit /b 1
)

if not exist "web\dist\index.html" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo [ERROR] web/dist is missing and npm was not found. Install Node.js first.
    pause
    exit /b 1
  )
  echo [2/3] Building frontend: npm install + npm run build...
  pushd web
  call npm install --no-audit --no-fund
  if errorlevel 1 (
    echo npm install failed.
    popd
    pause
    exit /b 1
  )
  call npm run build
  if errorlevel 1 (
    echo Frontend build failed.
    popd
    pause
    exit /b 1
  )
  popd
) else (
  echo [2/3] Using existing web\dist
)

echo [3/3] Starting Package Studio: http://127.0.0.1:8765
uv run --project . python server.py %*
set "CODE=%ERRORLEVEL%"
echo.
echo Server exited with code %CODE%. Press any key to close.
pause
exit /b %CODE%
