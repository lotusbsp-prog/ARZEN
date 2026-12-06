@echo off
chcp 65001 >nul
REM Windows 시작할 때 아르젠을 작업 표시줄에 내린 채로 자동 실행 (시작프로그램 폴더에 바로가기 생성)
cd /d "%~dp0.."
set "ARZEN_ROOT=%CD%"
set "ARZEN_PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%ARZEN_PYW%" for /f "delims=" %%p in ('where pythonw 2^>nul') do if not defined FOUND (set "ARZEN_PYW=%%p" & set FOUND=1)
if not exist "%ARZEN_PYW%" (
  echo [실패] pythonw.exe 를 찾지 못했어요. Python 설치를 확인해 주세요.
  pause
  exit /b 1
)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\ARZEN.lnk'); $s.TargetPath=$env:ARZEN_PYW; $s.Arguments='gui.pyw --minimized'; $s.WorkingDirectory=$env:ARZEN_ROOT; $s.Description='ARZEN'; $s.Save()"
if errorlevel 1 (
  echo [실패] 바로가기를 만들지 못했어요.
) else (
  echo [완료] 이제 Windows를 켜면 아르젠이 작업 표시줄에 내려간 채로 시작돼요.
  echo        끄려면 scripts\startup_off.bat 실행
)
pause
