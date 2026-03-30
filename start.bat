@echo off
title BS Algo Trader
echo.
echo  ================================================
echo   BS Algo Trader - Starting...
echo  ================================================
echo.

:: Check if running from PyInstaller bundle or development
if exist "%~dp0BS_Algo.exe" (
    "%~dp0BS_Algo.exe"
) else if exist "%~dp0bs_algo\main.py" (
    python "%~dp0bs_algo\main.py"
) else (
    echo ERROR: Cannot find BS_Algo.exe or bs_algo\main.py
    echo Please ensure files are intact.
    pause
)
