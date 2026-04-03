@echo off
title BS Algo Trader
echo.
echo  ================================================
echo   BS Algo Trader v1.0.0
echo  ================================================
echo.
echo Starting server...
echo.
cd /d "%~dp0"
python bs_algo\main.py
echo.
echo Server stopped. Press any key to exit.
pause
