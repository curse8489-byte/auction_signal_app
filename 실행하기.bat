@echo off
cd /d "%~dp0"
python --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.10+ from https://www.python.org/downloads/
    pause
    exit /b 1
)
python "%~dp0run_app.py"
if errorlevel 1 (
    echo.
    echo [ERROR] App exited with an error.
    pause
)
