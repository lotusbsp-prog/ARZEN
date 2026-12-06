# 새 PC에 아르젠 설치하기

어느 PC에서든 이 순서대로 하면 된다. 마지막에 `scripts\check.bat`으로 점검한다.

## 1. 저장소 받기
- 소스트리에서 `lotusbsp-prog/ARZEN`을 원하는 폴더에 클론한다 (예: `문서\ARZEN`)
- Git에 없는 것(PC마다 따로 준비): `tools/`(llama.cpp), `models/`(모델), `data/`(기억·할 일·루틴), `config.json`, `apps.json`

## 2. 파이썬
- python.org 또는 PowerShell에서 `winget install Python.Python.3.12`
- 설치 후 PowerShell을 새로 열어야 `python`이 잡힌다
- Microsoft Store 가짜 `python`이 먼저 잡히면: 설정 → 앱 → 고급 앱 설정 → 앱 실행 별칭에서 python.exe 끄기

## 3. llama.cpp (엔진)
GitHub `ggml-org/llama.cpp` Releases에서 PC에 맞는 Windows 빌드를 받아 `tools\llama.cpp\`에 푼다.
`llama-server.exe`가 그 폴더 바로 안에 있어야 한다.

| PC | 받을 것 |
|---|---|
| NVIDIA 그래픽카드 있음 (`nvidia-smi`가 됨) | Windows x64 (CUDA 12) + 같은 버전의 CUDA DLLs (둘 다 같은 폴더에) |
| 내장 그래픽만 (Intel/AMD) | Windows x64 (Vulkan) |

## 4. 모델
Hugging Face에서 GGUF 파일을 받아 `models\`에 넣는다. 점검 프로그램이 PC에 맞는 크기를 추천한다.

| 그래픽 메모리(VRAM) | 추천 |
|---|---|
| 10GB 이상 | Qwen3-8B Q4_K_M |
| 6GB 이상 | Qwen3-4B Q4_K_M |
| 그 외 (노트북 내장 그래픽 등) | Qwen3-4B Q4_K_M, 너무 느리면 1.7B |

모델이 여러 개면 `config.json`에 `"model_file": "파일이름.gguf"`로 고른다. 없으면 이름순 첫 번째를 쓴다.

## 5. 점검
`scripts\check.bat` 실행 → ❌가 없으면 준비 완료.

점검 항목: 파이썬·tkinter, config.json, GPU, llama.cpp 빌드 종류(GPU가 있는데 CUDA 빌드가 아니면 경고), 모델, 바탕화면·문서·다운로드 실제 위치(OneDrive 여부), 만든 기능(skills)의 경로 문제, data 폴더 쓰기, 엔진 연결.

## 6. 실행
`scripts\arzen.bat` (창) 또는 `scripts\run.bat` (터미널)

## 여러 PC에서 같은 아르젠 쓰기 (기억·할 일·루틴·만든 기능 공유)

각 PC의 `config.json`에 같은 동기화 폴더를 적는다. 예 (OneDrive):
```json
{"data_dir": "%OneDrive%\\ARZEN-data"}
```
- 처음 켤 때 그 PC에 있던 기억·할 일·루틴·만든 기능을 공유 폴더로 **복사**한다 (이미 있는 파일은 덮어쓰지 않음)
- 실행 기록(`actions.log`)·엔진 로그는 PC마다 따로 남는다
- 승인한 기능(skills)도 공유되므로 한 PC에서 승인하면 다른 PC에서도 바로 쓴다
- **동시에 두 PC에서 켜 두지 말 것.** 다른 PC에서 켜져 있으면 시작할 때 경고가 뜬다 (막지는 않음). 동기화 중인 파일을 두 곳에서 고치면 OneDrive가 충돌 사본을 만들 수 있다
- `scripts\check.bat`에서 "데이터 위치(공유)"로 확인할 수 있다

## PC마다 다를 수 있는 것
- **노트북**: 충전기 연결 + 전원 모드 '최고 성능'에서 응답이 몇 배 빠르다 (배터리면 시작할 때 안내가 뜬다)
- **바탕화면이 OneDrive로 옮겨진 PC**: 아르젠 기본 기능은 실제 위치를 자동으로 찾는다. 다만 예전에 만든 기능(skills) 중 경로를 직접 추측한 것은 점검에서 ⚠로 표시되니 "그 기능 고쳐줘"로 다시 만든다
- **프로그램 설치 위치**: 롤·디코 등이 기본 위치가 아니면 `apps.json`에 등록한다 (README 참고)
- **기억·할 일·루틴·만든 기능**: 기본은 PC마다 따로. 공유하려면 위의 data_dir 설정
