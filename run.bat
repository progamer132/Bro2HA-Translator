@echo off
title Bro2HA Translator
echo ==========================================================
echo   Bro2HA Translator
echo   Listening to Discord / Desktop audio only
echo ==========================================================
echo.
echo Launching PyQt6 Live Caption App...
python app.py
if errorlevel 1 (
    echo.
    echo Something went wrong. Press any key to inspect errors...
    pause
)
