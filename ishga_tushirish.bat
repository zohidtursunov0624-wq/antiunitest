@echo off
title AntiUniTest Server
echo AntiUniTest platformasi ishga tushmoqda...
start "" "http://localhost:8000"
python "%~dp0backend\server.py"
pause
