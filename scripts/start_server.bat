@echo off
chcp 65001 >nul
REM llama-server 실행 스크립트
REM 모델: 아래 MODEL을 직접 지정하거나, 비워 두면 models 폴더의 첫 번째 .gguf를 사용한다.

set ROOT=%~dp0..
set LLAMA_DIR=%ROOT%\tools\llama.cpp
set MODEL=

if not defined MODEL (
    for %%f in ("%ROOT%\models\*.gguf") do if not defined MODEL set "MODEL=%%~ff"
)
if not defined MODEL (
    echo [오류] models 폴더에 .gguf 모델 파일이 없습니다.
    pause
    exit /b 1
)
echo 사용 모델: %MODEL%

if not exist "%LLAMA_DIR%\llama-server.exe" (
    echo [오류] %LLAMA_DIR%\llama-server.exe 가 없습니다. README의 2단계를 확인하세요.
    pause
    exit /b 1
)
if not exist "%MODEL%" (
    echo [오류] 모델 파일이 없습니다: %MODEL%
    pause
    exit /b 1
)

REM -ngl 99 : 모든 레이어를 GPU에 올림 / -c 8192 : 문맥 길이
"%LLAMA_DIR%\llama-server.exe" -m "%MODEL%" --jinja -ngl 99 -c 8192 --host 127.0.0.1 --port 8080
