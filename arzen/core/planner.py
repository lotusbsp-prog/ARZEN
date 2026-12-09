"""사용자 입력을 일반 대화 / 작업 요청 / 되묻기로 분류하고 작업 계획을 만든다.

LLM은 계획(JSON)만 만든다. 계획은 여기서 도구 목록 기준으로 검증되며,
검증을 통과하지 못한 계획은 실행 대상이 될 수 없다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..llm import LLMBackend, LLMError, Message
from .tools import MEMORY_TOOLS, ROUTINE_TOOLS, SKILL_TOOLS, TOOLS, Risk, tools_prompt

CHAT, ACTION, CLARIFY = "chat", "action", "clarify"
MAX_ACTIONS = 5
CONTEXT_MESSAGES = 4  # 문맥 의존 명령("그거 꺼줘") 판단용 최근 메시지 수
SHOW_FILES = 15       # 계획 설명에 보여 줄 대상 파일 수


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict[str, str]

    @property
    def spec(self):
        return TOOLS[self.tool]


@dataclass
class Plan:
    kind: str
    actions: list[Action] = field(default_factory=list)
    question: str = ""
    errors: list[str] = field(default_factory=list)
    # 승인 전에 ACTION ENGINE이 확정한 실제 대상 (작업 번호 → {"files": [...], "dest": ...})
    resolved: dict[int, dict] = field(default_factory=dict)

    @property
    def max_risk(self) -> Risk | None:
        order = [Risk.READ, Risk.LIGHT, Risk.CHANGE, Risk.DANGER]
        risks = [a.spec.risk for a in self.actions]
        return max(risks, key=order.index) if risks else None

    def describe(self) -> str:
        lines = []
        for i, a in enumerate(self.actions, 1):
            args = ", ".join(f"{k}={v}" for k, v in a.args.items())
            target = f" ({args})" if args else ""
            lines.append(f"{i}. {a.spec.title}{target} [{a.spec.risk.value}]")
            info = self.resolved.get(i - 1)
            if info:
                files = info.get("files", [])
                shown = files[:SHOW_FILES]
                lines += [f"   - {f}" for f in shown]
                if len(files) > len(shown):
                    lines.append(f"   - 외 {len(files) - len(shown)}개")
                if info.get("dest"):
                    lines.append(f"   → {info['dest']}")
        return "\n".join(lines)


def build_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": [CHAT, ACTION, CLARIFY]},
            "question": {"type": "string"},
            "actions": {
                "type": "array",
                "maxItems": MAX_ACTIONS,
                "items": {
                    "type": "object",
                    "properties": {
                        "tool": {"type": "string", "enum": list(TOOLS)},
                        "args": {"type": "object"},
                    },
                    "required": ["tool", "args"],
                },
            },
        },
        "required": ["type"],
    }


_PLANNER_TEMPLATE = """너는 AI 비서 '아르젠'의 요청 분류기다. 사용자의 마지막 말을 보고 JSON 하나만 출력한다.

분류 기준:
- 컴퓨터 조작이 필요한 요청 → {{"type": "action", "actions": [...]}}
- 일반 대화, 질문, 설명, 글쓰기 요청 → {{"type": "chat"}}
- 조작 요청인데 대상이 불분명함 → {{"type": "clarify", "question": "한국어 질문"}}
{unsupported_rule}

사용 가능한 도구 (이 목록 밖의 도구는 절대 쓰지 않는다):
{tools}
{skills}
예시:
사용자: 크롬 켜줘 → {{"type": "action", "actions": [{{"tool": "app.launch", "args": {{"name": "크롬"}}}}]}}
사용자: 유튜브 틀어줘 → {{"type": "action", "actions": [{{"tool": "web.open", "args": {{"url": "https://www.youtube.com"}}}}]}}
사용자: 디코 끄고 롤 켜 → {{"type": "action", "actions": [{{"tool": "app.terminate", "args": {{"name": "디스코드"}}}}, {{"tool": "app.launch", "args": {{"name": "리그 오브 레전드"}}}}]}}
사용자: 볼륨 좀 올려 → {{"type": "action", "actions": [{{"tool": "system.volume", "args": {{"action": "up"}}}}]}}
사용자: 소리 꺼 → {{"type": "action", "actions": [{{"tool": "system.volume", "args": {{"action": "mute"}}}}]}}
사용자: 10분 뒤에 라면 다 됐다고 알려줘 → {{"type": "action", "actions": [{{"tool": "timer.set", "args": {{"duration": "10분", "message": "라면 다 됐어요"}}}}]}}
사용자: 7시 반에 깨워줘 → {{"type": "action", "actions": [{{"tool": "timer.set", "args": {{"at": "07:30", "message": "일어날 시간이에요"}}}}]}}
사용자: 타이머 다 취소해 → {{"type": "action", "actions": [{{"tool": "timer.cancel", "args": {{}}}}]}}
사용자: 노래 멈춰 → {{"type": "action", "actions": [{{"tool": "media.control", "args": {{"action": "play_pause"}}}}]}}
사용자: 다음 곡 → {{"type": "action", "actions": [{{"tool": "media.control", "args": {{"action": "next"}}}}]}}
사용자: 할 일에 웹프 과제 제출 추가해 → {{"type": "action", "actions": [{{"tool": "todo.add", "args": {{"text": "웹프 과제 제출"}}}}]}}
사용자: 할 일 뭐 있어 → {{"type": "action", "actions": [{{"tool": "todo.list", "args": {{}}}}]}}
사용자: 2번 다 했어 (앞 대화가 할 일 목록) → {{"type": "action", "actions": [{{"tool": "todo.done", "args": {{"id": "2"}}}}]}}
사용자: 완료한 할 일 지워 → {{"type": "action", "actions": [{{"tool": "todo.delete", "args": {{"id": "done"}}}}]}}
{skill_examples}사용자: 아르젠 꺼줘 → {{"type": "action", "actions": [{{"tool": "arzen.exit", "args": {{}}}}]}}
사용자: 지금 몇 시야 → {{"type": "action", "actions": [{{"tool": "system.time", "args": {{}}}}]}}
사용자: 다운로드 폴더에 뭐 있어 → {{"type": "action", "actions": [{{"tool": "file.list", "args": {{"folder": "다운로드"}}}}]}}
사용자: 바탕화면에서 보고서 찾아줘 → {{"type": "action", "actions": [{{"tool": "file.search", "args": {{"query": "보고서", "folder": "바탕화면"}}}}]}}
사용자: 이력서 파일 열어줘 (앞 대화에서 문서 폴더에 있다고 함) → {{"type": "action", "actions": [{{"tool": "file.open", "args": {{"folder": "문서", "name": "이력서"}}}}]}}
사용자: 다운로드에 있는 pdf 문서 폴더로 옮겨 → {{"type": "action", "actions": [{{"tool": "file.move", "args": {{"folder": "다운로드", "pattern": "*.pdf", "dest": "문서"}}}}]}}
사용자: 다운로드에 zip 파일 다 지워 → {{"type": "action", "actions": [{{"tool": "file.delete", "args": {{"folder": "다운로드", "pattern": "*.zip"}}}}]}}
사용자: 바탕화면에서 hwp 빼고 다 지워 → {{"type": "action", "actions": [{{"tool": "file.delete", "args": {{"folder": "바탕화면", "pattern": "*", "exclude": "*.hwp"}}}}]}}
사용자: 브리핑해줘 → {{"type": "action", "actions": [{{"tool": "system.briefing", "args": {{}}}}]}}
사용자: 배터리 몇 퍼야 → {{"type": "action", "actions": [{{"tool": "system.info", "args": {{"item": "battery"}}}}]}}
사용자: 컴퓨터 상태 어때 → {{"type": "action", "actions": [{{"tool": "system.info", "args": {{}}}}]}}
사용자: 방금 복사한 거 요약해줘 → {{"type": "action", "actions": [{{"tool": "clipboard.read", "args": {{}}}}]}}
사용자: 방금 답변 복사해줘 → {{"type": "action", "actions": [{{"tool": "clipboard.write", "args": {{}}}}]}}
사용자: 막걸리 만드는 법 알려줘 → {{"type": "chat"}}
사용자: 마지막에 켠 거 꺼줘 (앞 대화에서 크롬, 메모장 순서로 실행) → {{"type": "action", "actions": [{{"tool": "app.terminate", "args": {{"name": "메모장"}}}}]}}
사용자: 그거 꺼줘 (앞 대화에 대상이 없음) → {{"type": "clarify", "question": "어떤 프로그램을 끌까요?"}}"""


_ROUTINE_EXAMPLES = (
    '사용자: 게임 모드 만들어줘, 디코랑 롤 켜고 볼륨 올리는 걸로 → {"type": "action", "actions": '
    '[{"tool": "routine.save", "args": {"name": "게임 모드", "request": "디코 켜고 롤 켜고 볼륨 올려"}}]}\n'
    '사용자: 게임 모드 켜줘 (루틴 목록에 게임 모드 있음) → {"type": "action", "actions": '
    '[{"tool": "routine.run", "args": {"name": "게임 모드"}}]}\n'
)


_MEMORY_EXAMPLES = (
    '사용자: 저번에 내가 막걸리 얘기한 거 뭐였지? → {"type": "action", "actions": '
    '[{"tool": "memory.search", "args": {"query": "막걸리"}}]}\n'
    '사용자: 스키 얘기한 기억 지워 → {"type": "action", "actions": '
    '[{"tool": "memory.forget", "args": {"query": "스키"}}]}\n'
)


def build_prompt(skill_lines: list[str] | None = None, routine_names: list[str] | None = None,
                 memory: bool = False) -> str:
    """분류 지시문.
    skill_lines: None이면 스킬 기능 꺼짐, 리스트면 지금까지 만든 기능 목록.
    routine_names: None이면 루틴 기능 꺼짐(실행 엔진 없음), 리스트면 저장된 루틴 이름."""
    exclude: set[str] = set()
    extra, examples = "", ""
    if memory:
        examples += _MEMORY_EXAMPLES
    else:
        exclude |= MEMORY_TOOLS
    if routine_names is None:
        exclude |= ROUTINE_TOOLS
    else:
        extra += f"\n저장된 루틴 (routine.run 으로 실행): {', '.join(routine_names) or '(아직 없음)'}\n"
        examples += _ROUTINE_EXAMPLES
    if skill_lines is None:
        return _PLANNER_TEMPLATE.format(
            unsupported_rule='- 아래 도구로 할 수 없는 조작 요청 → {"type": "chat"}',
            tools=tools_prompt(exclude=exclude | SKILL_TOOLS), skills=extra, skill_examples=examples,
        )
    made = "\n".join(skill_lines) if skill_lines else "(아직 없음)"
    return _PLANNER_TEMPLATE.format(
        unsupported_rule=("- 아래 도구로 할 수 없는 컴퓨터 작업 → 만든 기능 목록에 맞는 게 있으면 skill.run, "
                          "없으면 skill.create\n"
                          "- 비슷한 도구가 있어도 요청을 그대로 끝까지 해낼 수 없으면 skill.create "
                          "(파일 새로 만들기·내용 쓰기, 크기·날짜 비교, 정렬, 개수 세기, 이름 바꾸기 등은 도구에 없다)"),
        tools=tools_prompt(exclude=exclude),
        skills=extra + f"\n만든 기능 목록 (skill.run 으로 실행):\n{made}\n",
        skill_examples=examples + (
            '사용자: 바탕화면에 오늘 날짜로 폴더 만들어줘 (만든 기능 목록에 없음) → {"type": "action", "actions": '
            '[{"tool": "skill.create", "args": {"name": "make_date_folder", "goal": "바탕화면에 오늘 날짜(YYYY-MM-DD) 이름의 폴더를 만든다"}}]}\n'
            '사용자: 날짜 폴더 또 만들어줘 (목록에 make_date_folder 있음) → {"type": "action", "actions": '
            '[{"tool": "skill.run", "args": {"name": "make_date_folder"}}]}\n'
            '사용자: 바탕화면에 메모.txt 만들고 안녕이라고 써줘 (목록에 없음) → {"type": "action", "actions": '
            '[{"tool": "skill.create", "args": {"name": "write_text_file", "goal": "바탕화면에 텍스트 파일을 만든다. '
            'input은 \'파일이름|내용\' 형식. 같은 이름 파일이 있으면 덮어쓰지 않는다", "input": "메모.txt|안녕"}}]}\n'
            '사용자: 바탕화면에 할일.txt 만들고 장보기라고 써줘 (목록에 write_text_file 있음) → {"type": "action", "actions": '
            '[{"tool": "skill.run", "args": {"name": "write_text_file", "input": "할일.txt|장보기"}}]}\n'
            '사용자: 아까 그거 크기를 MB로 나오게 고쳐줘 (앞 대화에서 find_largest_file 실행) → {"type": "action", "actions": '
            '[{"tool": "skill.fix", "args": {"name": "find_largest_file", "problem": "크기를 MB 단위로 보여 준다"}}]}\n'
            '사용자: write_text_file 기능 지워 → {"type": "action", "actions": '
            '[{"tool": "skill.delete", "args": {"name": "write_text_file"}}]}\n'
            '사용자: 다운로드에서 제일 큰 파일 알려줘 (목록에 없음) → {"type": "action", "actions": '
            '[{"tool": "skill.create", "args": {"name": "find_largest_file", "goal": "다운로드 폴더에서 크기가 가장 큰 '
            '파일의 이름과 크기를 알려 준다"}}]}\n'
        ),
    )


PLANNER_PROMPT = build_prompt(None)


class Planner:
    def __init__(self, backend: LLMBackend, skills=None, routines=None, memory: bool = False) -> None:
        """skills: 스킬 관리자 (prompt_lines() 제공), routines: 루틴 저장소 (names() 제공). None이면 해당 기능 꺼짐."""
        self.backend = backend
        self.skills = skills
        self.routines = routines
        self.memory = memory
        self.schema = build_schema()

    def _messages(self, user_text: str, history: list[Message] | None) -> list[Message]:
        context = ""
        recent = (history or [])[-CONTEXT_MESSAGES:]
        if recent:
            names = {"user": "사용자", "assistant": "아르젠"}
            context = "앞 대화:\n" + "\n".join(
                f"{names.get(m.role, m.role)}: {m.content[:200]}" for m in recent
            ) + "\n\n"
        return [
            Message("system", self.prompt()),
            Message("user", f"{context}사용자의 마지막 말: {user_text}"),
        ]

    def prompt(self) -> str:
        return build_prompt(self.skills.prompt_lines() if self.skills else None,
                            self.routines.names() if self.routines else None, self.memory)

    def warmup(self) -> None:
        self.backend.warmup(self._messages("안녕", None))

    def plan(self, user_text: str, history: list[Message] | None = None) -> Plan:
        messages = self._messages(user_text, history)
        try:
            raw = self.backend.chat_json(messages, self.schema)
        except LLMError as e:
            # 분류에 실패하면 안전하게 일반 대화로 처리한다.
            return Plan(CHAT, errors=[str(e)])
        plan = validate(raw)
        if not self.skills and any(a.tool in SKILL_TOOLS for a in plan.actions):
            return Plan(CHAT, errors=["스킬 기능이 꺼져 있음"])
        if not self.routines and any(a.tool in ROUTINE_TOOLS for a in plan.actions):
            return Plan(CHAT, errors=["루틴 기능이 꺼져 있음"])
        if not self.memory and any(a.tool in MEMORY_TOOLS for a in plan.actions):
            return Plan(CHAT, errors=["기억 기능이 꺼져 있음"])
        return plan


def validate(raw: dict) -> Plan:
    """LLM 출력을 검증한다. 문제가 있으면 일반 대화로 되돌린다."""
    kind = raw.get("type")
    if kind == CLARIFY:
        question = str(raw.get("question") or "").strip()
        if question:
            return Plan(CLARIFY, question=question)
        return Plan(CHAT, errors=["clarify인데 질문이 없음"])
    if kind != ACTION:
        return Plan(CHAT)

    items = raw.get("actions")
    if not isinstance(items, list) or not items:
        return Plan(CHAT, errors=["action인데 작업이 없음"])
    if len(items) > MAX_ACTIONS:
        return Plan(CHAT, errors=[f"작업이 {MAX_ACTIONS}개를 넘음"])

    actions: list[Action] = []
    errors: list[str] = []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            errors.append(f"{i}번 작업 형식 오류")
            continue
        tool = item.get("tool")
        spec = TOOLS.get(tool) if isinstance(tool, str) else None
        if spec is None:
            errors.append(f"{i}번: 등록되지 않은 도구 {tool!r}")
            continue
        args_in = item.get("args") if isinstance(item.get("args"), dict) else {}
        args: dict[str, str] = {}
        for key in spec.params:  # 등록된 인수만 받고 나머지는 버린다
            value = args_in.get(key)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{i}번 {tool}: 인수 '{key}' 누락")
                break
            args[key] = value.strip()
        else:
            for key in spec.optional:
                value = args_in.get(key)
                if isinstance(value, str) and value.strip():
                    args[key] = value.strip()
            if tool == "web.open" and not args["url"].startswith(("https://", "http://")):
                errors.append(f"{i}번 web.open: 주소 형식 오류 {args['url']!r}")
                continue
            actions.append(Action(tool, args))

    if errors:
        # 일부라도 잘못된 계획은 실행하지 않는다.
        return Plan(CHAT, errors=errors)
    # "아르젠 꺼줘"를 프로그램 종료로 잘못 잡은 경우 → 아르젠 종료로 바로잡는다
    actions = [Action("arzen.exit", {})
               if a.tool == "app.terminate" and _is_self(a.args["name"]) else a
               for a in actions]
    return Plan(ACTION, actions=actions)


SELF_NAMES = {"아르젠", "arzen", "argen", "너", "너자신", "비서"}


def _is_self(name: str) -> bool:
    return name.replace(" ", "").lower() in SELF_NAMES
