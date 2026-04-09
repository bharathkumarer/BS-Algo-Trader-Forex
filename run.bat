@echo off
title BS Algo Trader
echo.
echo  ================================================
echo   BS Algo Trader v1.0.0
echo  ================================================
echo.

:: ── Step 1: Check Python ──────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  Python not found. Downloading and installing Python 3.12...
    echo  This may take a few minutes. Please wait.
    echo.

    :: Download Python installer using PowerShell
    powershell -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.9/python-3.12.9-amd64.exe' -OutFile '%TEMP%\python_installer.exe'"

    if errorlevel 1 (
        echo  ERROR: Failed to download Python. Check your internet connection.
        pause
        exit /b 1
    )

    :: Install Python silently with PATH option
    "%TEMP%\python_installer.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1

    if errorlevel 1 (
        echo  ERROR: Python installation failed. Please install manually from https://www.python.org/downloads/
        pause
        exit /b 1
    )

    :: Refresh PATH so python is available in this session
    for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v PATH 2^>nul') do set "PATH=%%B;%PATH%"

    echo  Python installed successfully.
    echo.
)

:: ── Step 2: Install dependencies ─────────────────────────────────────────
echo  Installing / updating dependencies...
echo.
python -m pip install --upgrade pip --quiet
python -m pip install fastapi uvicorn pandas mibian smartapi-python pyotp cryptography websockets aiofiles jinja2 python-multipart requests MetaTrader5 --quiet
python -m pip install "pandas-ta==0.3.14b0" --pre --quiet
echo  Dependencies ready.
echo.

:: ── Step 3: Start server ──────────────────────────────────────────────────
echo  Starting BS Algo Trader... browser will open automatically.
echo.
cd /d "%~dp0"
python bs_algo\main.py
echo.
echo  Server stopped. Press any key to exit.
pause
