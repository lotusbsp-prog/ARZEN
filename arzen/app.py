"""CLI(main.py)와 GUI(gui.pyw)가 함께 쓰는 아르젠 조립 코드."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .actions import ActionEngine, OpsError, default_ops
from .actions.apps import AppRegistry
from .skills import SkillManager
from .assistant import Assistant, Writer
from .chat import Conversation
from .config import Settings
from .core import Planner
from .llm import LLMError, LlamaServerBackend
from .memory import MemoryManager, MemoryStore


def make_backend(settings: Settings) -> LlamaServerBackend:
    return LlamaServerBackend(
        base_url=settings.server_url,
        temperature=settings.temperature,
        max_tokens=settings.max_tokens,
        disable_thinking=settings.disable_thinking,
        top_p=settings.top_p,
        top_k=settings.top_k,
        min_p=settings.min_p,
        presence_penalty=settings.presence_penalty,
    )


@dataclass
class Session:
    assistant: Assistant
    memory: MemoryManager | None

    def warmup(self, notify: Callable[[str], None] = print) -> None:
        """첫 메시지가 느리지 않도록 분류·대화 지시문을 엔진에 미리 읽혀 둔다. 실패해도 계속 진행."""
        a = self.assistant
        steps = [("대화", a.conv.warmup)]
        if a.planner:
            steps.insert(0, ("명령 분류", a.planner.warmup))
        for i, (name, fn) in enumerate(steps, 1):
            notify(f"엔진 예열 중... ({i}/{len(steps)} {name})")
            try:
                fn()
            except LLMError as e:
                notify(f"[경고] 예열 실패, 첫 응답이 느릴 수 있어요: {e}")
                return

    def close(self, notify: Callable[[str], None] = print) -> None:
        """세션 종료: 이번 대화를 기억으로 정리한다. 실패해도 다음 실행 때 다시 정리된다."""
        if not self.memory:
            return
        notify("(이번 대화를 기억으로 정리하는 중...)")
        try:
            self.memory.finish()
        except (LLMError, KeyboardInterrupt):
            notify("[경고] 정리하지 못했어요. 다음 실행 때 자동으로 정리해요.")


def build_session(
    settings: Settings,
    root: Path,
    backend: LlamaServerBackend,
    write: Writer = print,
    notify: Callable[[str], None] = print,
    alert: Callable[[str], None] | None = None,
) -> Session:
    memory: MemoryManager | None = None
    memory_context = ""
    if settings.memory_enabled:
        store = MemoryStore(root / settings.memory_db)
        memory = MemoryManager(
            store, backend,
            summary_count=settings.memory_summary_count,
            context_max_chars=settings.memory_context_max_chars,
        )
        if store.pending_sessions():
            notify("(지난 대화를 정리하는 중...)")
        try:
            memory.begin()
        except LLMError as e:
            notify(f"[경고] 지난 대화 정리 실패, 다음 실행 때 다시 시도해요: {e}")
            memory.session_id = store.start_session()
        memory_context = memory.build_context()

    conv = Conversation(
        backend, settings.system_prompt, settings.max_history_turns,
        memory_context=memory_context,
        on_message=memory.record if memory else None,
    )
    engine: ActionEngine | None = None
    skills: SkillManager | None = None
    if settings.planner_enabled and settings.actions_enabled:
        try:
            ops = default_ops()
            apps, warnings = AppRegistry.from_file(root / "apps.json")
            for w in warnings:
                notify(f"[경고] {w}")
            if settings.skills_enabled:
                skills = SkillManager(root / "skills", backend, folders=ops.known_folders())
            engine = ActionEngine(ops, log_path=root / "data" / "actions.log",
                                  apps=apps, on_alert=alert,
                                  todo_path=root / "data" / "todos.json", skills=skills,
                                  routine_path=root / "data" / "routines.json")
            for w in (engine.todos.load_warning, engine.routines.load_warning):
                if w:
                    notify(f"[경고] {w}")
        except OpsError as e:
            notify(f"[안내] {e} 작업은 계획만 보여드려요.")
    planner = (Planner(backend, skills=skills, routines=engine.routines if engine else None)
               if settings.planner_enabled else None)
    assistant = Assistant(conv, planner, engine, write=write, debug=settings.debug)
    return Session(assistant, memory)
