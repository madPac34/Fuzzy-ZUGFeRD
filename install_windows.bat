@echo off
setlocal

cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install_windows.ps1"
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Installation failed with exit code %EXIT_CODE%.
    if "%NO_PAUSE%"=="0" pause
    exit /b %EXIT_CODE%
)

if "%NO_PAUSE%"=="0" (
    echo.
    pause
)
exit /b 0
