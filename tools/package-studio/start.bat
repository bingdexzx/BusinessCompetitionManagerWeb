@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

rem Low integrity (e.g. started from a sandboxed terminal) cannot create folders
rem in Desktop/Documents even with an administrator token.
whoami /groups 2>nul | findstr /C:"S-1-16-4096" >nul 2>nul
if not errorlevel 1 (
  echo [ERROR] Running at low integrity: creating folders will be denied.
  echo Start this file by double-clicking it in File Explorer.
  pause
  exit /b 3
)

where uv >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uv was not found.
  echo Install uv first: https://docs.astral.sh/uv/
  echo Then reopen the terminal and check: uv --version
  pause
  exit /b 1
)

echo [1/2] uv sync...
uv sync --project .
if errorlevel 1 (
  echo [WARN] uv sync failed - trying to start with the existing .venv anyway.
  echo        ^(offline is fine as long as dependencies are already installed^)
)

echo [2/2] Starting BCM Package Studio...
uv run --project . python app.py %*
set "CODE=%ERRORLEVEL%"
echo.
echo Studio exited with code %CODE%. Press any key to close.
pause
exit /b %CODE%
