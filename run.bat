@echo off
title BS Algo Trader
echo.
echo  ================================================
echo   BS Algo Trader v1.0.0
echo  ================================================
echo.

:: Check Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python is not installed or not in PATH.
    echo  Please install Python 3.12 from https://www.python.org/downloads/
    echo  Make sure to check "Add Python to PATH" during installation.
    echo.
    pause
    exit /b 1
)

echo  Installing / updating dependencies...
echo.
python -m pip install fastapi uvicorn pandas mibian smartapi-python pyotp cryptography websockets aiofiles jinja2 python-multipart
python -m pip install pandas-ta --index-url https://pypi.org/simple/ || python -m pip install git+https://github.com/twopirllc/pandas-ta.git@main
echo  Dependencies ready.
echo.
echo  Starting server...
echo.
cd /d "%~dp0"
python bs_algo\main.py
echo.
echo Server stopped. Press any key to exit.
pause
