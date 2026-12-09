@echo off
chcp 65001 >nul
REM 아르젠 전체 점검: 설치 점검 + 실제 Windows 기능 점검 (아무것도 지우거나 실행하지 않음)
cd /d "%~dp0.."
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" check.py
"%PY%" selftest.py
pause
