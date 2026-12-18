@echo off
rem Build the Galaxy (Android) app: makes the .apk file in this folder. See android\build_apk.py
cd /d "%~dp0"
python android\build_apk.py
echo.
pause
