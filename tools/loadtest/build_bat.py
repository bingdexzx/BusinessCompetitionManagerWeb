"""把 loadtest.py + loadtest_gui.py 打包成独立的 loadtest.bat（Windows 双击/任意目录可运行）。

原理：.bat 前段是批处理（找 Python、把自身内嵌的两个 Python 文件抽到临时目录执行），
后段依次是 loadtest.py（# ---PYTHON-MAIN---）与 loadtest_gui.py（# ---PYTHON-GUI---）源码；
批处理用 exit /b 提前结束，不会执行到 Python。修改源码后重新运行本脚本即可更新 .bat。
"""

import io
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(ROOT, 'loadtest.py')
GUI_SOURCE = os.path.join(ROOT, 'loadtest_gui.py')
TARGET = os.path.join(ROOT, 'loadtest.bat')

PREAMBLE = r'''@echo off
setlocal EnableExtensions
chcp 65001 >nul

rem ===========================================================================
rem  BCM loadtest launcher (single self-contained .bat)
rem  Usage:
rem    loadtest.bat            -> open GUI (tkinter)
rem    loadtest.bat --cli      -> command line interactive wizard
rem    loadtest.bat --base-url http://127.0.0.1:8000 --username admin --users 20 --duration 60
rem    loadtest.bat --help     -> show all options
rem  Requires Python 3.10+ only. Reports default to reports\loadtest next to this file.
rem ===========================================================================

set "SELF=%~f0"
set "REPORT_DIR=%~dp0reports\loadtest"
set "PY="

rem Prefer the py launcher (avoids the Microsoft Store python stub)
py -3 -c "import sys; sys.exit(0)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo.
    echo [ERROR] Python 3 not found. Please install Python 3.10+ from https://www.python.org/downloads/
    echo         and check "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

set "TMPDIR=%TEMP%\bcm_loadtest_%RANDOM%%RANDOM%"
mkdir "%TMPDIR%" >nul 2>nul

rem Extract embedded loadtest.py and loadtest_gui.py from this file into TMPDIR
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; $src=Get-Content -LiteralPath $env:SELF -Encoding UTF8; $m=[Array]::IndexOf($src,'# ---PYTHON-MAIN---'); $g=[Array]::IndexOf($src,'# ---PYTHON-GUI---'); if($m -lt 0 -or $g -lt 0){Write-Host '[ERROR] embedded script marker not found'; exit 2}; $src[($m+1)..($g-1)] | Set-Content -LiteralPath (Join-Path $env:TMPDIR 'loadtest.py') -Encoding UTF8; $src[($g+1)..($src.Count-1)] | Set-Content -LiteralPath (Join-Path $env:TMPDIR 'loadtest_gui.py') -Encoding UTF8"
if errorlevel 1 (
    echo [ERROR] failed to extract embedded scripts.
    rmdir /s /q "%TMPDIR%" >nul 2>nul
    pause
    exit /b 1
)

set "GUI_ARG="
if "%~1"=="" set "GUI_ARG=--gui"

%PY% -X utf8 "%TMPDIR%\loadtest.py" --report-dir "%REPORT_DIR%" %GUI_ARG% %*
set "CODE=%ERRORLEVEL%"

rmdir /s /q "%TMPDIR%" >nul 2>nul

if "%~1"=="" pause
exit /b %CODE%

rem ===========================================================================
rem  Embedded Python sources below (batch exits above; do not run manually)
rem ===========================================================================
'''

main_source = io.open(SOURCE, encoding='utf-8').read().replace('\r\n', '\n')
gui_source = io.open(GUI_SOURCE, encoding='utf-8').read().replace('\r\n', '\n')

with io.open(TARGET, 'w', encoding='utf-8', newline='') as fh:
    content = (PREAMBLE + '# ---PYTHON-MAIN---\n' + main_source
               + '\n# ---PYTHON-GUI---\n' + gui_source)
    fh.write(content.replace('\n', '\r\n'))

print(f'已生成 {TARGET}（{len(content)} 字符）')
