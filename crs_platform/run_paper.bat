@echo off
title 공정의뢰서1
rem 가상매매 서버를 켜고 웹페이지를 연다. 서버 창(최소화)을 닫으면 4시간봉 확인이 멈춘다.
cd /d "%~dp0"
start "공정의뢰서1" /min python tools\paper_server.py
