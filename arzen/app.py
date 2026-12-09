"""CLI(main.py)와 GUI(gui.pyw)가 함께 쓰는 아르젠 조립 코드."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .actions import ActionEngine, OpsError, default_ops
from .actions.apps import AppRegistry
from .skills import SkillManager
from .assistant import Assistant, Writer, is_recall_question
from .chat import Conversation
from .config import Settings
from .core import Planner
from .llm import LLMError, LlamaServerBackend
from .memory import MemoryManager, MemoryStore
from .shared import Paths, acquire_lock, migrate, release_lock, resolve_paths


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
    paths: Paths | None = None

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

    def catch_up(self, notify: Callable[[str], None] = print) -> None:
        """엔진이 막 켜졌을 때: 미뤄 둔 지난 대화 요약을 정리하고 기억 문맥을 새로 읽는다."""
        if not self.memory:
            return
        if self.memory.store.pending_sessions(exclude=self.memory.session_id):
            notify("지난 대화 정리 중...")
            try:
                self.memory.summarize_pending()
            except LLMError as e:
                notify(f"[경고] 지난 대화 정리 실패, 다음에 다시 시도해요: {e}")
        self.assistant.conv.memory_context = self.memory.build_context()

    def rest(self, notify: Callable[[str], None] = print) -> None:
        """엔진을 끄기 전: 지금까지 대화를 기억으로 정리하고 새 대화로 넘어간다."""
        if self.memory:
            try:
                self.memory.finish()
            except LLMError as e:
                notify(f"[경고] 대화 정리 실패, 다음에 다시 시도해요: {e}")
            self.memory.session_id = self.memory.store.start_session()
            self.assistant.conv.memory_context = self.memory.build_context()
        self.assistant.conv.reset()

    def close(self, notify: Callable[[str], None] = print) -> None:
        """세션 종료: 이번 대화를 기억으로 정리한다. 실패해도 다음 실행 때 다시 정리된다."""
        try:
            self._close_memory(notify)
        finally:
            if self.paths:
                release_lock(self.paths)

    def _close_memory(self, notify: Callable[[str], None]) -> None:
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
    defer_summary: bool = False,
) -> Session:
    """defer_summary=True: 엔진 없이 시작 (지난 대화 요약은 엔진이 켜질 때 Session.catch_up 에서)."""
    try:
        paths = resolve_paths(root, settings.data_dir)
    except ValueError as e:
        notify(f"[경고] {e} → 이 PC의 data 폴더를 대신 써요.")
        paths = resolve_paths(root, "data")
    if paths.shared:
        copied = migrate(root, paths)
        if copied:
            notify(f"(이 PC의 데이터를 공유 폴더로 복사했어요: {', '.join(copied)})")
        warning = acquire_lock(paths)
        if warning:
            notify(f"[경고] {warning}")

    memory: MemoryManager | None = None
    memory_context = ""
    if settings.memory_enabled:
        store = MemoryStore(paths.memory_db)
        memory = MemoryManager(
            store, backend,
            summary_count=settings.memory_summary_count,
            context_max_chars=settings.memory_context_max_chars,
            skip_question=is_recall_question,
        )
        if defer_summary:
            memory.session_id = store.start_session()
        else:
            if store.pending_sessions():
                notify("(지난 대화를 정리하는 중...)")
            try:
                memory.begin()
            except LLMError as e:
                notify(f"[경고] 지난 대화 정리 실패, 다음 실행 때 다시 시도해요: {e}")
                memory.session_id = store.start_session()
        try:
            cleaned = memory.refilter_summaries()
            if cleaned:
                notify(f"(예전 기억 요약 {cleaned}개에서 추측·근거 없는 문장을 정리했어요)")
        except Exception as e:  # 정리 실패해도 시작은 계속
            notify(f"[경고] 예전 기억 정리 실패: {e}")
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
                skills = SkillManager(paths.skills, backend, folders=ops.known_folders())
            engine = ActionEngine(ops, log_path=paths.actions_log,
                                  apps=apps, on_alert=alert,
                                  todo_path=paths.todos, skills=skills,
                                  routine_path=paths.routines, memory=memory)
            for w in (engine.todos.load_warning, engine.routines.load_warning):
                if w:
                    notify(f"[경고] {w}")
        except OpsError as e:
            notify(f"[안내] {e} 작업은 계획만 보여드려요.")
    planner = (Planner(backend, skills=skills, routines=engine.routines if engine else None,
                       memory=memory is not None)
               if settings.planner_enabled else None)
    memory_search = None
    if memory:
        # 지금 대화는 이미 문맥에 있으니 검색에서 뺀다
        memory_search = lambda q: memory.store.search(  # noqa: E731
            q, exclude_session=memory.session_id, skip_question=is_recall_question)
    assistant = Assistant(conv, planner, engine, write=write, debug=settings.debug,
                          memory_search=memory_search)
    return Session(assistant, memory, paths)
