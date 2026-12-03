@echo off
chcp 65001 >nul
REM 아르젠 실행: scripts\run.bat  (디버그: scripts\run.bat --debug)
cd /d "%~dp0.."
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" main.py %*
