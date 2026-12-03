"""스트리밍 응답에서 <think>...</think> 블록을 제거한다.

Qwen3 계열은 추론 모드를 끄더라도 빈 think 블록을 출력할 수 있어서,
조각 경계에서 태그가 잘려도 동작하도록 상태를 유지한다.
"""
from __future__ import annotations

OPEN = "<think>"
CLOSE = "</think>"


def _partial_suffix(text: str, tag: str) -> int:
    """text 끝부분이 tag의 앞부분과 겹치는 길이."""
    for n in range(min(len(text), len(tag) - 1), 0, -1):
        if tag.startswith(text[-n:]):
            return n
    return 0


class ThinkFilter:
    def __init__(self) -> None:
        self._buf = ""
        self._inside = False
        self._strip_leading = True

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while True:
            if self._inside:
                idx = self._buf.find(CLOSE)
                if idx == -1:
                    keep = len(CLOSE) - 1
                    self._buf = self._buf[-keep:]
                    break
                self._buf = self._buf[idx + len(CLOSE):]
                self._inside = False
                self._strip_leading = True
                continue

            if self._strip_leading:
                self._buf = self._buf.lstrip()
                if not self._buf:
                    break
                self._strip_leading = False

            idx = self._buf.find(OPEN)
            if idx == -1:
                cut = _partial_suffix(self._buf, OPEN)
                out.append(self._buf[: len(self._buf) - cut])
                self._buf = self._buf[len(self._buf) - cut:]
                break
            out.append(self._buf[:idx])
            self._buf = self._buf[idx + len(OPEN):]
            self._inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._inside else self._buf
        self._buf = ""
        return rest
