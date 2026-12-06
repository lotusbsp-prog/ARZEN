@echo off
chcp 65001 >nul
REM Windows 시작 시 자동 실행 끄기 (시작프로그램 폴더의 ARZEN 바로가기 삭제)
set "LNK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\ARZEN.lnk"
if exist "%LNK%" (
  del "%LNK%"
  echo [완료] 자동 실행을 껐어요.
) else (
  echo 자동 실행이 원래 꺼져 있어요.
)
pause
