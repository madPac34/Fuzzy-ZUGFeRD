@echo off
setlocal EnableDelayedExpansion

cd /d "%~dp0"

set "HOST=127.0.0.1"
set "PORT=8000"
if not "%~1"=="" set "PORT=%~1"

if not exist ".venv\Scripts\zugferd-map.exe" (
    echo [setup] Creating Python virtual environment in .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [error] Failed to create virtual environment. Ensure Python 3.11+ is installed and on PATH.
        exit /b 1
    )
    ".venv\Scripts\pip.exe" install --upgrade pip -q
    ".venv\Scripts\pip.exe" install -e . -q
)

set "MUSTANG_JAR=tools\Mustang-CLI-2.26.0.jar"
set "MUSTANG_SHA256=42D7868CB68264874A7B8CAB4C3587B03B23CCC7CD72373DA917F66758BB9736"

if not exist "%MUSTANG_JAR%" (
    if not exist "tools" mkdir tools
    echo [setup] Downloading Mustang-CLI-2.26.0.jar...
    powershell -NoProfile -Command ^
      "Invoke-WebRequest -Uri 'https://www.mustangproject.org/deploy/Mustang-CLI-2.26.0.jar' -OutFile '%MUSTANG_JAR%'; " ^
      "$h = (Get-FileHash -Algorithm SHA256 '%MUSTANG_JAR%').Hash; " ^
      "if ($h -ne '%MUSTANG_SHA256%') { Remove-Item '%MUSTANG_JAR%'; throw 'SHA256 mismatch for Mustang-CLI' }"
)

echo Starting ZUGFeRD Forge Studio at http://%HOST%:%PORT% ...
start "" "http://%HOST%:%PORT%"
".venv\Scripts\zugferd-map.exe" serve --host %HOST% --port %PORT%
