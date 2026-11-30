@echo off
title Bro2HA Translator - setup
cd /d "%~dp0"
echo ==========================================================
echo   Bro2HA Translator - one-time setup
echo   1) installs the Python packages from requirements.txt
echo   2) creates a Desktop shortcut with the app icon
echo ==========================================================
echo.
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Installation failed. Install Python 3.10+ from python.org,
    echo tick "Add python.exe to PATH", then run setup.bat again.
    pause
    exit /b 1
)
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1"
echo.
echo Setup finished. Open "Bro2HA Translator" from your Desktop.
pause
