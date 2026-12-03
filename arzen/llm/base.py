"""LLM 백엔드 공통 인터페이스.

CORE는 이 인터페이스만 사용한다. llama.cpp, Ollama 등 실제 엔진은
이 클래스를 구현한 백엔드로 갈아끼운다.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator, Literal

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str

    def to_dict(self) -> dict:
        return {"role": self.role, "content": self.content}


class LLMError(RuntimeError):
    """백엔드 연결/응답 오류."""


def extract_json(text: str) -> dict:
    """텍스트에서 첫 번째 JSON 객체를 꺼낸다."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"JSON을 찾을 수 없음: {text[:100]!r}")
    try:
        obj = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"JSON 파싱 실패: {e}") from e
    if not isinstance(obj, dict):
        raise LLMError("JSON 객체가 아님")
    return obj


class LLMBackend(ABC):
    @abstractmethod
    def stream_chat(self, messages: list[Message]) -> Iterator[str]:
        """응답 텍스트를 조각 단위로 생성한다."""

    def chat(self, messages: list[Message]) -> str:
        return "".join(self.stream_chat(messages))

    def chat_json(self, messages: list[Message], schema: dict) -> dict:
        """JSON 객체로 응답받는다. 기본 구현은 텍스트에서 JSON을 추출한다."""
        return extract_json(self.chat(messages))

    def warmup(self, messages: list[Message]) -> None:
        """지시문을 엔진에 미리 읽혀 둔다 (응답은 버림). 지원하지 않는 백엔드는 아무것도 안 함."""

    def health_check(self) -> bool:
        return True
