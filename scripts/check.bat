@echo off
chcp 65001 >nul
REM 아르젠 설치 점검
cd /d "%~dp0.."
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" check.py
pause
