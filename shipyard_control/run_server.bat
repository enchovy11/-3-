@echo off
rem ============================================================
rem  Shipyard material transport control server - Windows launcher
rem  Double-click this file. Close the window (or Ctrl+C) to stop.
rem ============================================================
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo [ERROR] Python 3 is not installed.
  echo   1. Download Python 3.8 or newer from https://www.python.org/downloads/
  echo   2. During setup, CHECK "Add python.exe to PATH".
  echo   3. Run this file again.
  echo.
  pause
  exit /b 1
)
%PY% server.py %*
echo.
echo Server stopped.
pause
