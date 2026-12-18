@echo off
rem Binance demo auto-trader (live-testnet folder). Close this window to stop.
chcp 65001 >nul
cd /d "%~dp0"
set "LIVE_HOME=%~dp0live-testnet"
title demo-trader
python tools\live_trader.py run
echo.
echo stopped. press any key to close.
pause >nul
