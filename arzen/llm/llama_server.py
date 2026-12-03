"""llama.cpp의 llama-server(OpenAI 호환 API)에 연결하는 백엔드.

표준 라이브러리만 사용하며, 프록시 설정을 무시하고 로컬 서버에 직접 붙는다.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterator

from .base import LLMBackend, LLMError, Message, extract_json
from .think_filter import ThinkFilter

# 시스템 프록시를 거치지 않도록 빈 ProxyHandler 사용 (오프라인/로컬 전용)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _SchemaRejected(Exception):
    """서버가 response_format(json_schema)을 지원하지 않음."""


class LlamaServerBackend(LLMBackend):
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        temperature: float = 0.6,
        max_tokens: int = 1024,
        timeout: float = 300.0,
        disable_thinking: bool = True,
        top_p: float = 0.8,
        top_k: int = 20,
        min_p: float = 0.05,
        presence_penalty: float = 0.5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.top_p = top_p
        self.top_k = top_k
        self.min_p = min_p
        self.presence_penalty = presence_penalty
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.disable_thinking = disable_thinking

    def health_check(self) -> bool:
        try:
            with _OPENER.open(self.base_url + "/health", timeout=3) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError):
            return False

    # --- 내부 ---
    def _payload(self, messages: list[Message], **extra) -> dict:
        payload: dict = {
            "messages": [m.to_dict() for m in messages],
            "temperature": self.temperature,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "min_p": self.min_p,
            "presence_penalty": self.presence_penalty,
            "max_tokens": self.max_tokens,
        }
        if self.disable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        payload.update(extra)
        return payload

    def _open(self, payload: dict):
        req = urllib.request.Request(
            self.base_url + "/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            return _OPENER.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            if e.code == 400 and "response_format" in payload:
                raise _SchemaRejected(body) from e
            raise LLMError(f"llama-server 오류 {e.code}: {body}") from e
        except (urllib.error.URLError, OSError) as e:
            raise LLMError(
                f"llama-server({self.base_url})에 연결할 수 없습니다. "
                "scripts\\start_server.bat 을 먼저 실행했는지 확인하세요."
            ) from e

    # --- 공개 API ---
    def stream_chat(self, messages: list[Message]) -> Iterator[str]:
        resp = self._open(self._payload(messages, stream=True))
        think = ThinkFilter()
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content")
                if delta:
                    text = think.feed(delta)
                    if text:
                        yield text
        tail = think.flush()
        if tail:
            yield tail

    def warmup(self, messages: list[Message]) -> None:
        """같은 앞부분(지시문)을 미리 처리시켜 서버 캐시에 남긴다. 이후 요청은 새 부분만 처리한다."""
        resp = self._open(self._payload(messages, stream=False, max_tokens=1, cache_prompt=True))
        with resp:
            resp.read()

    def chat_json(self, messages: list[Message], schema: dict) -> dict:
        """서버의 JSON 스키마 강제 기능으로 항상 형식이 맞는 JSON을 받는다.
        서버가 이 기능을 거부하면 일반 응답에서 JSON을 추출한다."""
        payload = self._payload(
            messages,
            stream=False,
            temperature=0.1,
            max_tokens=300,
            response_format={"type": "json_schema", "json_schema": {"schema": schema}},
        )
        try:
            resp = self._open(payload)
        except _SchemaRejected:
            return super().chat_json(messages, schema)
        with resp:
            body = json.loads(resp.read().decode("utf-8"))
        try:
            content = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("llama-server 응답 형식이 예상과 다름") from e
        think = ThinkFilter()
        return extract_json(think.feed(content) + think.flush())
