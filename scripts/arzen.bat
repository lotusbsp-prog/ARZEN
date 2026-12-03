@echo off
REM 아르젠 창 실행 (콘솔 없이). 엔진은 창이 자동으로 켜고 끈다.
cd /d "%~dp0.."
set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" gui.pyw
