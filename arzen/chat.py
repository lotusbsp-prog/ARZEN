"""대화 상태(문맥)를 관리한다."""
from __future__ import annotations

from typing import Callable, Iterator

from .llm import LLMBackend, Message
from .llm.lang_filter import ForeignWordFilter

MessageHook = Callable[[str, str], None]


class Conversation:
    def __init__(
        self,
        backend: LLMBackend,
        system_prompt: str,
        max_history_turns: int = 20,
        memory_context: str = "",
        on_message: MessageHook | None = None,
        korean_only: bool = True,
    ) -> None:
        self.backend = backend
        self.system_prompt = system_prompt
        self.max_history_turns = max_history_turns
        self.memory_context = memory_context
        self.on_message = on_message
        self.korean_only = korean_only  # 답변에 섞인 한자·일본 문자·베트남어 단어 걸러 내기
        self._history: list[Message] = []

    @property
    def history(self) -> list[Message]:
        return list(self._history)

    def reset(self) -> None:
        self._history.clear()

    def ask_stream(self, user_text: str, context: str = "") -> Iterator[str]:
        """context: 이번 질문에만 붙일 참고 자료 (예: 기억 검색 결과). 대화 기록에는 원래 질문만 남는다."""
        self._history.append(Message("user", user_text))
        messages = self._build_messages()
        if context:
            messages[-1] = Message("user", f"{context}\n\n[질문]\n{user_text}")
        parts: list[str] = []
        lang = ForeignWordFilter() if self.korean_only else None
        try:
            for chunk in self.backend.stream_chat(messages):
                if lang:
                    chunk = lang.feed(chunk)
                if chunk:
                    parts.append(chunk)
                    yield chunk
            if lang:
                tail = lang.flush()
                if tail:
                    parts.append(tail)
                    yield tail
        except BaseException:
            # 실패한 질문은 기록에서 제거해서 문맥이 꼬이지 않게 한다.
            self._history.pop()
            raise
        reply = "".join(parts).strip()
        self._history.append(Message("assistant", reply))
        if self.on_message:
            self.on_message("user", user_text)
            self.on_message("assistant", reply)
        self._trim()

    def add_exchange(self, user_text: str, assistant_text: str) -> None:
        """LLM 대화 없이 처리한 주고받기(작업 계획, 되묻기)를 문맥에 남긴다."""
        self._history.append(Message("user", user_text))
        self._history.append(Message("assistant", assistant_text))
        if self.on_message:
            self.on_message("user", user_text)
            self.on_message("assistant", assistant_text)
        self._trim()

    def ask(self, user_text: str) -> str:
        return "".join(self.ask_stream(user_text))

    def warmup(self) -> None:
        self.backend.warmup([Message("system", self.system_text()), Message("user", "안녕")])

    def system_text(self) -> str:
        if not self.memory_context:
            return self.system_prompt
        return (
            f"{self.system_prompt}\n\n"
            "[이전 대화 기억]\n"
            "아래는 과거 대화의 요약이다. 관련 있을 때만 자연스럽게 활용하고, "
            "요약 내용을 그대로 읽어 주지 않는다.\n"
            f"{self.memory_context}"
        )

    def _build_messages(self) -> list[Message]:
        return [Message("system", self.system_text()), *self._history]

    def _trim(self) -> None:
        limit = self.max_history_turns * 2
        if len(self._history) > limit:
            self._history = self._history[-limit:]
