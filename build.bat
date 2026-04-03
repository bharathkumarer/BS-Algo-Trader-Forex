@echo off
echo.
echo ================================================
echo   BS Algo Trader - Building .exe
echo ================================================
echo.
echo Installing dependencies...
pip install -r requirements.txt
echo.
echo Building with PyInstaller...
pyinstaller BS_Algo.spec --noconfirm
echo.
echo Build complete! Output in dist\BS_Algo\
echo.
pause
