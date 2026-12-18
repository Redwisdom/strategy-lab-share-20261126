@echo off
rem Check the Azure server bot (live-testnet). Double-click to run. Read-only: changes nothing.
chcp 65001 >nul
title server-check
set "IP=YOUR_SERVER_IP"
set "FOLDER=live-testnet"
ssh -i "%USERPROFILE%\.ssh\oracle_crs" -o ConnectTimeout=15 azureuser@%IP% "cd crs && echo [service] $(systemctl is-active crs@%FOLDER%) since $(systemctl show -p ActiveEnterTimestamp --value crs@%FOLDER%) && echo [server time] $(date '+%%F %%T') && echo && echo [recent log] && tail -n 15 %FOLDER%/log.txt"
echo.
echo press any key to close.
pause >nul
