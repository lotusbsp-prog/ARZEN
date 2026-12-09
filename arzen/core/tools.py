"""아르젠이 사용할 수 있는 작업(도구) 목록.

LLM은 여기 등록된 도구 이름과 인수만 계획에 넣을 수 있다.
실행은 ACTION ENGINE, 승인은 SECURITY가 담당한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Risk(str, Enum):
    READ = "읽기"       # 상태 조회만 함 → 바로 실행
    LIGHT = "간단"      # 위험 없고 바로 되돌릴 수 있는 변경 (볼륨, 타이머) → 바로 실행
    CHANGE = "변경"     # 프로그램 실행/종료, 파일 이동 등 → 승인 필요
    DANGER = "위험"     # 삭제 등 → 승인 필요, 대상 목록을 반드시 보여 줌


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str                      # 사용자에게 보여 줄 한국어 이름
    description: str                # LLM에게 보여 줄 설명
    params: dict[str, str] = field(default_factory=dict)    # 필수 인수: 설명
    optional: dict[str, str] = field(default_factory=dict)  # 선택 인수: 설명
    risk: Risk = Risk.READ


FOLDER_HELP = "폴더"
PATTERN_HELP = "대상 파일 (*.zip, 보고서, * 등)"
# 모든 파일 도구에 공통인 설명은 한 번만 보여 준다 (지시문 길이 = 응답 속도)
FOLDER_NOTE = "폴더는 바탕화면, 문서, 다운로드, 사진, 음악, 동영상 중 하나. 하위 폴더는 다운로드/과제 형식."

TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec("app.launch", "프로그램 실행", "설치된 프로그램을 실행한다",
                 {"name": "프로그램 이름"}, risk=Risk.CHANGE),
        ToolSpec("app.terminate", "프로그램 종료", "실행 중인 프로그램을 종료한다",
                 {"name": "프로그램 이름"}, risk=Risk.CHANGE),
        ToolSpec("web.open", "웹사이트 열기", "기본 브라우저로 웹사이트를 연다",
                 {"url": "https:// 로 시작하는 주소"}, risk=Risk.CHANGE),
        ToolSpec("arzen.exit", "아르젠 종료", "아르젠(자기 자신)을 종료한다. 아르젠을 끄라거나 잘 자라고 할 때"),
        ToolSpec("system.volume", "볼륨 조절", "스피커 볼륨을 올리거나 내리거나 음소거한다",
                 {"action": "up, down, mute 중 하나"}, {"amount": "바꿀 양(%) 숫자, 생략하면 10"},
                 risk=Risk.LIGHT),
        ToolSpec("media.control", "미디어 조작", "재생 중인 음악·영상을 멈추거나 넘긴다",
                 {"action": "play_pause, next, prev 중 하나"}, risk=Risk.LIGHT),
        ToolSpec("todo.add", "할 일 추가", "할 일 목록에 항목을 추가한다", {"text": "할 일 내용"},
                 risk=Risk.LIGHT),
        ToolSpec("todo.list", "할 일 보기", "할 일 목록을 보여 준다"),
        ToolSpec("todo.done", "할 일 완료", "할 일을 완료로 표시한다", {"id": "번호"}, risk=Risk.LIGHT),
        ToolSpec("todo.delete", "할 일 삭제", "할 일을 목록에서 지운다",
                 {"id": "번호(여러 개면 1,3), done(완료한 것 전부), all(전부) 중 하나"}, risk=Risk.CHANGE),
        ToolSpec("timer.set", "타이머·알람", "정해진 시간 뒤나 정해진 시각에 알려 준다",
                 {}, {"duration": "얼마 뒤 (10분, 1시간 30분, 30초)", "at": "몇 시 (07:30 형식)",
                      "message": "알려 줄 내용"}, risk=Risk.LIGHT),
        ToolSpec("timer.list", "타이머 목록", "설정된 타이머와 알람을 보여 준다"),
        ToolSpec("timer.cancel", "타이머 취소", "타이머를 취소한다",
                 {}, {"id": "취소할 번호, 생략하면 전부"}, risk=Risk.LIGHT),
        ToolSpec("memory.search", "기억 찾기", "예전 대화에서 사용자가 말한 내용을 찾는다",
                 {"query": "찾을 핵심 단어 (예: 막걸리, 과제 마감)"}),
        ToolSpec("memory.forget", "기억 지우기", "예전 대화 기억에서 특정 내용을 지운다",
                 {"query": "지울 내용의 핵심 단어"}, risk=Risk.CHANGE),
        ToolSpec("routine.save", "루틴 저장", "여러 작업을 이름 하나로 묶어 저장한다",
                 {"name": "루틴 이름", "request": "루틴이 할 작업들을 한 문장으로"}, risk=Risk.LIGHT),
        ToolSpec("routine.run", "루틴 실행", "저장한 루틴을 실행한다", {"name": "루틴 이름"}, risk=Risk.LIGHT),
        ToolSpec("routine.list", "루틴 목록", "저장한 루틴 목록을 보여 준다"),
        ToolSpec("routine.delete", "루틴 삭제", "저장한 루틴을 지운다", {"name": "루틴 이름"}, risk=Risk.CHANGE),
        ToolSpec("skill.create", "새 기능 만들기",
                 "위 도구로 할 수 없는 컴퓨터 작업을 위해 파이썬 기능을 새로 만들고 실행한다",
                 {"name": "영문 소문자와 밑줄로 된 기능 이름 (예: make_date_folder)",
                  "goal": "기능이 할 일을 구체적으로. 값이 필요하면 input 형식도 적는다"},
                 {"input": "이번 실행에 넘길 값"}, risk=Risk.LIGHT),
        ToolSpec("skill.run", "만든 기능 실행", "전에 만든 기능을 실행한다",
                 {"name": "기능 이름"}, {"input": "기능에 넘길 추가 정보"}, risk=Risk.LIGHT),
        ToolSpec("skill.list", "만든 기능 목록", "지금까지 만든 기능 목록을 보여 준다"),
        ToolSpec("skill.fix", "만든 기능 고치기", "만든 기능의 코드를 고쳐서 다시 실행한다",
                 {"name": "기능 이름"}, {"problem": "고칠 점", "input": "이번 실행에 넘길 값"}, risk=Risk.LIGHT),
        ToolSpec("skill.delete", "만든 기능 지우기", "만든 기능을 지운다 (복원 가능)",
                 {"name": "기능 이름"}, risk=Risk.CHANGE),
        ToolSpec("process.list", "실행 중인 프로그램 확인", "현재 실행 중인 프로그램 목록을 확인한다"),
        ToolSpec("system.time", "현재 시각 확인", "현재 날짜와 시각을 확인한다"),
        ToolSpec("system.briefing", "오늘 브리핑", "오늘 날짜, 남은 할 일, 걸어 둔 알람을 한 번에 보여 준다"),
        ToolSpec("system.info", "컴퓨터 상태 확인", "배터리, CPU, 메모리(램), 디스크 용량, 그래픽카드 상태를 확인한다",
                 {}, {"item": "battery, cpu, ram, disk, gpu 중 하나, 생략하면 전부"}),
        ToolSpec("clipboard.read", "복사한 내용 보기",
                 "사용자가 복사해 둔(클립보드) 글을 읽는다. 복사한 거 요약·번역·설명해 달라고 할 때"),
        ToolSpec("clipboard.write", "클립보드에 복사", "글을 클립보드에 복사한다",
                 {}, {"text": "복사할 글. 생략하면 아르젠의 직전 답변"}, risk=Risk.LIGHT),
        ToolSpec("file.list", "폴더 내용 보기", "폴더 안의 파일 목록을 본다",
                 {"folder": FOLDER_HELP}),
        ToolSpec("file.search", "파일 찾기", "이름으로 파일을 찾는다",
                 {"query": "찾을 이름 (보고서, *.pdf 등)"}, {"folder": "폴더, 생략하면 전체"}),
        ToolSpec("file.open", "파일 열기", "파일을 기본 프로그램으로 연다",
                 {"folder": FOLDER_HELP, "name": "파일 이름 일부"}, risk=Risk.CHANGE),
        ToolSpec("file.move", "파일 옮기기", "폴더 안의 파일들을 다른 폴더로 옮긴다",
                 {"folder": FOLDER_HELP, "pattern": PATTERN_HELP, "dest": "옮길 폴더"},
                 {"exclude": "제외할 파일"}, risk=Risk.CHANGE),
        ToolSpec("file.delete", "파일 삭제(휴지통)", "폴더 안의 파일들을 휴지통으로 보낸다",
                 {"folder": FOLDER_HELP, "pattern": PATTERN_HELP},
                 {"exclude": "제외할 파일"}, risk=Risk.DANGER),
    ]
}


SKILL_TOOLS = {"skill.create", "skill.run", "skill.list", "skill.fix", "skill.delete"}
MEMORY_TOOLS = {"memory.search", "memory.forget"}
ROUTINE_TOOLS = {"routine.save", "routine.run", "routine.list", "routine.delete"}


def tools_prompt(exclude: set[str] = frozenset()) -> str:
    lines = []
    for t in TOOLS.values():
        if t.name in exclude:
            continue
        args = [f'"{k}": {v}' for k, v in t.params.items()]
        args += [f'"{k}"(선택): {v}' for k, v in t.optional.items()]
        lines.append(f"- {t.name}: {t.description} ({', '.join(args) or '인수 없음'})")
    lines.append(f"※ {FOLDER_NOTE}")
    return "\n".join(lines)
