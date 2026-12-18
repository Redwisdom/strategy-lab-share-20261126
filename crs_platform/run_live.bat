@echo off
title 공정의뢰서2
rem 공정의뢰서2: 바이낸스 실전 자동매매 (tools\live_trader.py run). 설정: live\config.json
cd /d "%~dp0"
if not exist live\config.json (
  python tools\live_trader.py init
  echo.
  echo [안내] live\config.json 을 메모장으로 열어 서브 계정별 API 키와 코인별 금액을 채워 주세요.
  echo 그다음 PowerShell 에서 차례로 실행:
  echo     python tools\live_trader.py check
  echo     python tools\live_trader.py start
  echo 시작한 뒤에 이 파일을 다시 더블클릭하면 실전 매매가 계속 돌아갑니다.
  echo.
  pause
  exit /b
)
if not exist live\state.json (
  echo [안내] 아직 시작하지 않았습니다. PowerShell 에서 먼저 차례로 실행해 주세요:
  echo     python tools\live_trader.py check
  echo     python tools\live_trader.py start
  echo 시작한 뒤에 이 파일을 다시 더블클릭하면 실전 매매가 계속 돌아갑니다.
  echo.
  pause
  exit /b
)
start "공정의뢰서2" /min cmd /c "python tools\live_trader.py run & echo. & echo [안내] 실전 매매가 멈췄습니다. 위 메시지를 확인해 주세요. & pause"
