@echo off
rem CRS 매매 앱(APK) 만들기. 결과: CRS-v버전.apk  (서버에 올려 업데이트 배포: python app\build_app.py --publish "고친 내용")
chcp 65001 >nul
cd /d "%~dp0"
python app\build_app.py
echo.
pause
