@echo off
echo Deploying Firestore security rules...
echo.
echo If not logged in, run: firebase login
echo.
cd /d "%~dp0"
firebase deploy --only firestore:rules --project bs-algo-trader
echo.
pause
