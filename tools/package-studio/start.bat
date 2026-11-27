@echo off
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"

rem Writing local package folders may need elevation; ask for it directly.
powershell -NoProfile -Command "if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { exit 1 }"
if errorlevel 1 (
  if defined BCM_STUDIO_NO_ELEVATE goto after_elevate
  echo Requesting administrator permission...
  set "SELF=%~f0"
  set "HERE=%~dp0"
  set "ARGS=%*"
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "try { Start-Process -FilePath $env:SELF -WorkingDirectory $env:HERE -ArgumentList $env:ARGS -Verb RunAs } catch { exit 1 }"
  if errorlevel 1 (
    echo Elevation was cancelled. The tool needs write access to package folders.
    pause
  )
  exit /b
)
:after_elevate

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
