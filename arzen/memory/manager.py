"""세션 기억 관리: 대화 저장, 종료 시 요약, 시작 시 요약 불러오기."""
from __future__ import annotations

import re

from ..llm import LLMBackend, Message
from ..llm.lang_filter import has_foreign
from .store import NO_MEMORY, MemoryStore, StoredMessage, search_terms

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

# 추측 표현: 요약은 확인된 사실만 남긴다
_SPECULATION = re.compile(r"수\s*있(다|음|었다)|것\s*같|아마|추정|가능성|듯하|듯이|모르겠")
GROUNDING_RATIO = 0.5  # 요약 한 줄의 핵심 단어 중 이 비율 이상이 실제 대화에 있어야 남긴다
MAX_SUMMARY_LINES = 5


# 요약 문장마다 거의 항상 들어가는 말 — 근거 판단에서 뺀다
_GENERIC_TERMS = {"사용자", "아르젠", "있다", "없다", "했다", "한다", "적이", "대해"}
_LATIN = re.compile(r"[a-z0-9]+")


def _grounded(term: str, source: str) -> bool:
    """단어가 대화에 나왔는지. 활용형 차이(실행했다/실행했어요)는 앞 두 글자로 본다."""
    if term in source:
        return True
    return len(term) >= 3 and not _LATIN.fullmatch(term) and term[:2] in source


def drop_recall_exchanges(messages: list[StoredMessage], skip_question) -> list[StoredMessage]:
    """기억을 묻는 질문과 바로 다음 답변을 뺀다 (물어본 것은 그 일이 있었다는 근거가 아님)."""
    if not skip_question:
        return messages
    out: list[StoredMessage] = []
    skip_next = False
    for m in messages:
        if skip_next and m.role == "assistant":
            skip_next = False
            continue
        skip_next = False
        if m.role == "user" and skip_question(m.content):
            skip_next = True
            continue
        out.append(m)
    return out


def clean_summary(raw: str, transcript: str) -> str:
    """모델이 쓴 요약에서 추측·외국어·대화에 근거 없는 줄을 버린다. 남는 게 없으면 '없음'."""
    if raw.strip() == NO_MEMORY:
        return NO_MEMORY
    source = transcript.lower()
    kept: list[str] = []
    for line in raw.splitlines():
        text = line.strip().lstrip("-•*·0123456789.) ").strip()
        if not text or text == NO_MEMORY:
            continue
        if _SPECULATION.search(text) or has_foreign(text):
            continue
        terms = [t for t in search_terms(text) if t not in _GENERIC_TERMS]
        if not terms:
            continue
        # 대화에 없는 영어 단어가 끼어 있으면 지어낸 내용 (예: 'something을 썼다')
        if any(_LATIN.fullmatch(t) and t not in source for t in terms):
            continue
        found = sum(1 for t in terms if _grounded(t, source))
        if found / len(terms) >= GROUNDING_RATIO:
            kept.append(f"- {text}")
    return "\n".join(kept[:MAX_SUMMARY_LINES]) or NO_MEMORY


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
        skip_question=None,
    ) -> None:
        self.store = store
        self.skip_question = skip_question  # 기억 질문 판별 함수 (요약 재료에서 제외)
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

    def refilter_summaries(self) -> int:
        """예전에 저장된 요약에도 지금 규칙(추측·근거 없음·기억 질문 제외)을 적용한다. 엔진 필요 없음.
        바뀐 세션 수를 돌려준다. 처음 바꿀 때 DB를 arzen.before-cleanup.db 로 한 번 백업한다."""
        changes: list[tuple[int, str]] = []
        for sid, summary in self.store.summarized_sessions():
            messages = drop_recall_exchanges(self.store.messages(sid), self.skip_question)
            transcript = format_transcript(messages, self.transcript_max_chars)
            cleaned = clean_summary(summary, transcript) if messages else NO_MEMORY
            if cleaned != summary:
                changes.append((sid, cleaned))
        if changes:
            self.store.backup_to(self.store.path.with_name("arzen.before-cleanup.db"))
            for sid, cleaned in changes:
                self.store.set_summary(sid, cleaned)
        return len(changes)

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
        messages = drop_recall_exchanges(self.store.messages(session_id), self.skip_question)
        if not messages:
            return NO_MEMORY
        transcript = format_transcript(messages, self.transcript_max_chars)
        result = self.backend.chat(
            [Message("system", SUMMARY_PROMPT), Message("user", transcript)]
        ).strip()
        return clean_summary(result, transcript)
