# ARZEN (아르젠)

인터넷 없이 내 PC에서 돌아가는 개인 AI 비서.

## 구성

- 추론 엔진: [llama.cpp](https://github.com/ggml-org/llama.cpp)의 `llama-server` (MIT)
- 모델: GGUF 파일을 직접 받아서 `models/`에 보관 (보조 PC: Qwen3-4B, 메인 PC: Qwen3-8B 예정)
- 파이썬 코드는 표준 라이브러리만 사용 (pip 설치 필요 없음)

## 할 수 있는 것

| 종류 | 예시 | 승인 |
|---|---|---|
| 대화 | 질문, 설명, 글쓰기 (이전 대화 기억) | - |
| 기억 찾기 | 저번에 막걸리 얘기 뭐였지?, 과제 마감 언제라고 했지? (모든 예전 대화에서 검색) | 바로 실행 |
| 기억 지우기 | 스키 얘기한 기억 지워 (지울 목록을 보여 준 뒤 대화 삭제·요약 비움, 현재 대화 제외) | 승인 |
| 프로그램 | 크롬 켜줘, 디코 꺼줘, 지금 뭐 실행 중이야 | 실행·종료는 승인 |
| 웹 | 유튜브 열어줘 | 승인 |
| 파일 | 다운로드에 뭐 있어, 보고서 찾아줘, pdf 문서로 옮겨, zip 다 지워(휴지통) | 열기·옮기기·삭제는 승인 |
| 볼륨 | 볼륨 올려, 30% 내려, 음소거 | 바로 실행 |
| 미디어 | 노래 멈춰, 다음 곡, 이전 곡 | 바로 실행 |
| 할 일 | 할 일에 과제 추가해, 할 일 뭐 있어, 2번 완료, 완료한 거 지워 | 삭제만 승인 |
| 타이머·알람 | 10분 뒤 알려줘, 7시 반에 깨워줘, 타이머 뭐 있어, 타이머 취소 | 바로 실행 |
| 루틴 | 게임 모드 만들어줘: 디코랑 롤 켜고 볼륨 올려, 게임 모드 켜줘, 루틴 뭐 있어 | 단계 등급대로 (삭제는 승인) |
| 새 기능 | (도구가 없는 작업) 바탕화면에 날짜 폴더 만들어줘, 만든 기능 뭐 있어, 그거 고쳐줘, 그 기능 지워 | 처음·고친 뒤 한 번 승인, 지우기 승인 |
| 클립보드 | 방금 복사한 거 요약해줘 / 번역해줘, 방금 답변 복사해줘 | 바로 실행 |
| 브리핑 | 브리핑해줘 (켤 때·날짜 바뀐 뒤 처음 부를 때 자동으로: 날짜, 남은 할 일, 알람) | 바로 실행 |
| 컴퓨터 상태 | 배터리 몇 퍼야, 램 얼마나 써, C드라이브 남은 용량, 컴퓨터 상태 어때 | 바로 실행 |
| 기타 | 지금 몇 시야, 아르젠 꺼줘 | 바로 실행 |

※ 여러 PC에서 같은 기억·할 일·루틴·만든 기능을 쓰려면 `config.json`의 `data_dir`을 동기화 폴더로 (SETUP.md).
※ 타이머는 아르젠이 켜져 있는 동안만 동작한다. 할 일(`data/todos.json`)과 루틴(`data/routines.json`)은 계속 남는다.
※ 루틴은 저장만 하고 바로 실행하지 않는다. 실행할 때 단계 중 승인이 필요한 작업이 있으면 전체를 보여 주고 승인을 받는다.

## 폴더 구조

```
ARZEN/
├─ gui.pyw                  # 채팅 창 (scripts\arzen.bat 으로 실행)
├─ main.py                  # 터미널 버전
├─ arzen/
│  ├─ config.py             # 설정 (config.json으로 덮어쓰기 가능)
│  ├─ chat.py               # 대화 문맥 관리
│  ├─ app.py                # CLI/GUI 공용 조립
│  ├─ doctor.py             # 설치 점검 항목
│  ├─ shared.py             # 데이터 위치(여러 PC 공유), 동시 사용 경고
│  ├─ controller.py         # 창용 백그라운드 처리·이벤트
│  ├─ server.py             # llama-server 자동 실행·종료
│  ├─ hotkey.py             # 전역 단축키(어디서든 부르기), 중복 실행 막기
│  ├─ assistant.py          # 한 턴 처리 흐름 (승인 대기 → 분류 → 실행/대화)
│  ├─ actions/              # ACTION ENGINE: 앱 별칭(apps.py), 실행(engine.py), 파일(files.py), 타이머(timers.py), 할 일(todos.py), 루틴(routines.py), OS 호출(system_ops.py)
│  ├─ security/             # 승인 판정, 승인 대상 고정, 보호 프로세스
│  ├─ skills/               # 스스로 만드는 기능 관리(manager.py), 별도 프로세스 실행기(runner.py)
│  ├─ core/                 # 요청 분류, 작업 계획(planner.py), 도구 목록(tools.py)
│  ├─ memory/               # 대화 저장(store.py), 세션 요약 기억(manager.py)
│  └─ llm/
│     ├─ base.py            # LLMBackend 인터페이스 (엔진 교체 지점)
│     ├─ llama_server.py    # llama-server 백엔드
│     └─ think_filter.py    # <think> 블록 제거
├─ skills/                  # 아르젠이 만든 기능 파일들 + 승인 기록(registry.json)
├─ check.py                 # 설치 점검 (scripts\check.bat)
├─ selftest.py              # 실제 Windows 기능 점검 (scripts\selftest.bat, 아무것도 지우지 않음)
├─ SETUP.md                 # 새 PC 설치 안내
├─ scripts/                 # arzen.bat(창), run.bat(터미널), check.bat(점검), start_server.bat(엔진), startup_on/off.bat(자동 실행), selftest.bat(전체 점검)
├─ tests/                   # 단위 테스트
├─ models/                  # (Git 제외) GGUF 모델 파일
└─ tools/llama.cpp/         # (Git 제외) llama.cpp 실행 파일
```

## 설치

어느 PC든 **[SETUP.md](SETUP.md)** 순서대로 설치한 뒤 `scripts\check.bat`으로 점검한다. 아래는 요약.

### 요약 (Windows, 인터넷 필요한 건 여기까지)

1. **Python 3.10 이상** 설치 확인: `python --version`
2. **llama.cpp 다운로드**
   - GitHub의 llama.cpp Releases 페이지에서 Windows용 zip을 받는다.
   - NVIDIA GPU면 `win-cuda` 빌드 zip과, 같은 CUDA 버전의 `cudart` zip을 함께 받는다.
   - 두 zip을 모두 `ARZEN\tools\llama.cpp\` 에 풀어서 `llama-server.exe`가 그 폴더 바로 안에 있게 한다.
3. **모델 다운로드**
   - Hugging Face의 `Qwen/Qwen3-8B-GGUF` 저장소에서 `Q4_K_M` GGUF 파일(약 5GB)을 받는다.
   - `ARZEN\models\` 에 넣는다.
   - 파일 이름이 `Qwen3-8B-Q4_K_M.gguf`가 아니면 `scripts\start_server.bat`의 `MODEL` 값을 실제 파일 이름으로 수정한다.
4. (선택) 설정 변경: `config.example.json`을 `config.json`으로 복사해서 수정한다.

## 실행

### 창으로 실행 (추천)
`scripts\arzen.bat` 더블클릭. 엔진이 꺼져 있으면 자동으로 켜고, 창을 닫으면 대화를 기억으로 정리한 뒤 엔진도 끈다.
오류가 나면 `data\gui-error.log`, 엔진 로그는 `data\llama-server.log`.

- **어디서든 부르기**: `Ctrl+Alt+A` → 창이 맨 앞으로, 다시 누르면 내려감. `Esc`도 내리기.
  단축키는 config.json의 `"hotkey"`로 바꿈 (예: `"ctrl+shift+space"`, 빈 문자열이면 끔).
- **Windows 시작 시 자동 실행**: `scripts\startup_on.bat` (작업 표시줄에 내린 채로 시작), 끄기는 `startup_off.bat`.
- 이미 켜져 있을 때 또 실행하면 새 창을 띄우지 않고 안내만 한다.
- **엔진 절약 (VRAM 반납)**
  - 30분 동안 안 쓰면 그동안 대화를 기억으로 정리하고 엔진을 끈다. 다음에 말 걸면 다시 켠다 (모델 불러오는 시간만큼 첫 답이 늦음).
    시간은 `"engine_idle_minutes"`로 바꾸고, `0`이면 안 끈다.
  - 자동 실행(`--minimized`)으로 켜지면 엔진은 처음 말 걸 때 켠다. 직접 켤 때도 이렇게 하려면 `"engine_on_demand": true`.
  - `start_server.bat`으로 따로 켠 엔진은 끄지 않는다.

### 터미널로 실행

터미널 두 개를 사용한다.

```powershell
# 터미널 1: 엔진 켜기 (모델 로딩 메시지가 끝날 때까지 대기)
cd $HOME\Documents\ARZEN
scripts\start_server.bat

# 터미널 2: 대화
cd $HOME\Documents\ARZEN
python main.py
```

실행: `scripts\run.bat` (디버그 표시: `scripts\run.bat --debug`)

명령어: `/초기화` 대화 기록 삭제, `/종료` 또는 "아르젠 꺼줘" 끝내기, 응답 중 `Ctrl+C` 응답 중단

## 스스로 만드는 기능 (skills, 개발자 모드)

기존 도구로 할 수 없는 컴퓨터 작업을 요청하면 아르젠이 `skills/이름.py`에 파이썬 기능을 직접 만든다.

1. 만든 코드의 설명, 위험해 보이는 코드(⚠ 삭제·외부 실행·네트워크 등), 코드 미리보기를 보여 주고 **처음 한 번 승인**을 받는다
2. 승인한 코드는 해시로 기록돼서(`skills/registry.json`) 다음부터는 승인 없이 바로 실행된다
3. 코드가 한 글자라도 바뀌면 다시 승인을 받는다
4. 별도 프로세스에서 60초 제한으로 실행된다 (멈추거나 오류가 나도 아르젠은 그대로)
5. "만든 기능 뭐 있어"로 목록 확인
6. 고치기: "아까 그거 MB로 나오게 고쳐줘" → 기존 코드·요청·최근 실행 오류로 다시 작성 (이전 코드는 `skills/_trash/`에 보관, 다시 승인 필요)
7. 지우기: "find_largest_file 지워" → 승인 후 `skills/_trash/`로 이동 (복원 가능)
8. 코드 형식이 틀리면(문법 오류 등) 오류를 알려 주고 자동으로 한 번 더 만든다
9. 끄기: `config.json`에 `"skills_enabled": false`

⚠ 경고 표시는 참고용이며 실행을 막지 않는다. 승인 전에 코드를 확인할 것.

## 내 프로그램 등록 (apps.json)

기본 목록(크롬, 엣지, 디코, 스팀, 롤, 발로, 카톡, 메모장 등)에 없거나 다른 경로에 설치한 프로그램은
`apps.example.json`을 `apps.json`으로 복사해서 등록한다. (`apps.json`은 Git에 올라가지 않음)

- `title`: 표시 이름, `aliases`: 부를 이름들, `processes`: 종료할 때 쓸 실행 파일 이름
- `path`(+`args`): 실행 파일 경로, 또는 `uri`: `steam://` 같은 주소
- 경로를 비우면 시작 메뉴 바로가기에서 이름으로 찾는다
- 기본 앱과 별칭이 겹치면 그 기본 앱은 내 등록으로 통째로 대체된다
- 시스템 핵심 프로세스(탐색기 등)는 등록해도 종료되지 않는다
- 수정 후 아르젠을 다시 켜야 적용된다. 잘못된 항목은 건너뛰고 시작할 때 경고로 알려 준다

## 오프라인 검증

1. 설치를 마친 뒤 Wi-Fi/랜선을 끈다.
2. 위 실행 순서대로 켜고 대화가 되는지 확인한다.

## 테스트

```powershell
python -m unittest discover tests -v
```

## 로드맵

1. [완료] 텍스트 오프라인 대화
2. [완료] MEMORY: SQLite 대화 저장 + 세션 요약 기억 (`data/arzen.db`, Git 제외)
3. [완료] CORE: 일반 대화 / 작업 요청 / 되묻기 분류, JSON 작업 계획 생성·검증
4. [완료] SECURITY + ACTION ENGINE: 승인 후 실행 (프로그램 실행·종료, 웹, 시각, 프로세스 목록)
5. [완료] FILE MANAGER: 사용자 폴더 안에서 목록·검색·열기·옮기기·삭제(휴지통), 승인 전 대상 확정
6. [진행 중] UI: tkinter 채팅 창, 엔진 자동 실행·종료, 승인 버튼
5. 음성 (STT, TTS, 호출어) - 완성 후
