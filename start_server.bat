@echo off
setlocal EnableDelayedExpansion

cd /d "%~dp0"

set "HOST=127.0.0.1"
set "PORT=8000"
if not "%~1"=="" set "PORT=%~1"

if not exist ".venv\Scripts\zugferd-map.exe" (
    echo [setup] Environment not yet installed. Running install_windows.bat first...
    call "%~dp0install_windows.bat" --no-pause
    if errorlevel 1 (
        echo.
        echo [ERROR] Setup did not complete cleanly. Cannot start webserver.
        pause
        exit /b 1
    )
)

if not exist "tools\Mustang-CLI-2.26.0.jar" (
    echo [setup] Mustang-CLI missing. Running install_windows.bat to complete setup...
    call "%~dp0install_windows.bat" --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

echo.
echo Starting ZUGFeRD Forge Studio at http://%HOST%:%PORT% ...
echo (Keep this window open while using the Studio. Press Ctrl+C to stop.)
echo.

REM Open browser 2 seconds after server starts
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://%HOST%:%PORT%"

".venv\Scripts\zugferd-map.exe" serve --host %HOST% --port %PORT%
if errorlevel 1 (
    echo.
    echo [ERROR] Webserver exited with an error. Try running install_windows.bat to repair dependencies.
    pause
    exit /b 1
)
