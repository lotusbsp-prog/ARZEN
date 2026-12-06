"""세션 기억 관리: 대화 저장, 종료 시 요약, 시작 시 요약 불러오기."""
from __future__ import annotations

from ..llm import LLMBackend, Message
from .store import NO_MEMORY, MemoryStore, StoredMessage

SUMMARY_PROMPT = f"""너는 대화 기록을 요약해서 AI 비서의 장기 기억으로 저장하는 역할이다.
아래 대화에서 다음 대화 때 참고할 가치가 있는 내용만 한국어로 요약한다.

규칙:
- 반드시 한국어로만 쓴다.
- '- '로 시작하는 항목 3~5개 이내로 쓴다.
- 사용자에 대한 내용만 쓴다: 사실, 선호, 요청, 결정, 진행 중인 일.
- 아르젠이 한 말, 인사, 잡담, '요청이 없었다' 같은 대화에 대한 설명은 쓰지 않는다.
- "~했었나?", "~던 적 있어?"처럼 예전 일을 물어본 질문은 쓰지 않는다 (물어본 것은 그 일이 있었다는 뜻이 아니다).
- 대화에 없는 내용은 절대 추가하지 않는다.
- 기억할 내용이 없으면 '{NO_MEMORY}' 한 단어만 쓴다."""

ROLE_NAMES = {"user": "사용자", "assistant": "아르젠"}


def format_transcript(messages: list[StoredMessage], max_chars: int) -> str:
    lines = [f"{ROLE_NAMES.get(m.role, m.role)}: {m.content}" for m in messages]
    text = "\n".join(lines)
    if len(text) > max_chars:
        # 문맥 한도를 넘지 않게 최근 부분만 남긴다.
        text = "(앞부분 생략)\n" + text[-max_chars:]
    return text


class MemoryManager:
    def __init__(
        self,
        store: MemoryStore,
        backend: LLMBackend,
        summary_count: int = 5,
        context_max_chars: int = 1500,
        transcript_max_chars: int = 4000,
    ) -> None:
        self.store = store
        self.backend = backend
        self.summary_count = summary_count
        self.context_max_chars = context_max_chars
        self.transcript_max_chars = transcript_max_chars
        self.session_id: int | None = None

    # --- 생명주기 ---
    def begin(self) -> int:
        """새 세션 시작. 반환값: 이번에 정리한 이전 세션 수."""
        processed = self.summarize_pending()
        self.session_id = self.store.start_session()
        return processed

    def finish(self) -> None:
        """현재 세션을 요약하고 종료. 실패하면 다음 실행 때 다시 시도된다."""
        if self.session_id is None:
            return
        sid, self.session_id = self.session_id, None
        if self.store.delete_session_if_empty(sid):
            return
        self.store.end_session(sid, self._summarize(sid))

    def summarize_pending(self) -> int:
        count = 0
        for sid in self.store.pending_sessions(exclude=self.session_id):
            if self.store.delete_session_if_empty(sid):
                continue
            self.store.end_session(sid, self._summarize(sid))
            count += 1
        return count

    # --- 대화 중 ---
    def record(self, role: str, content: str) -> None:
        if self.session_id is not None:
            self.store.add_message(self.session_id, role, content)

    def build_context(self) -> str:
        """지시문에 넣을 '이전 대화 기억' 텍스트. 최신 기억을 우선해서 길이를 맞춘다."""
        blocks: list[str] = []
        total = 0
        for s in reversed(self.store.recent_summaries(self.summary_count)):
            block = f"[{s.started_at[:10]}]\n{s.summary.strip()}"
            if total + len(block) > self.context_max_chars:
                break
            blocks.append(block)
            total += len(block)
        return "\n".join(reversed(blocks))

    # --- 내부 ---
    def _summarize(self, session_id: int) -> str:
        transcript = format_transcript(
            self.store.messages(session_id), self.transcript_max_chars
        )
        result = self.backend.chat(
            [Message("system", SUMMARY_PROMPT), Message("user", transcript)]
        ).strip()
        return result or NO_MEMORY
