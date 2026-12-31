@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo Python 3.10+ is required. Please install Python from https://www.python.org/downloads/
        pause
        exit /b 1
    )
    echo Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Failed to install dependencies.
        pause
        exit /b 1
    )
)

if not exist "app\node_modules\electron" (
    echo Installing the window...
    call npm ci --prefix app
    if errorlevel 1 (
        echo Node.js 22 or newer is required. Please install it from https://nodejs.org/
        pause
        exit /b 1
    )
)

call "%~dp0launch.bat"

