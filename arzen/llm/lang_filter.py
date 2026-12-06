"""스트리밍 답변에서 다른 언어 글자가 들어간 단어를 걸러 낸다.

작은 모델이 가끔 한국어 답 중간에 한자·일본 문자·베트남어 글자를 섞는다 (예: "bạn当时").
단어(공백·줄바꿈 단위)를 모은 뒤, 그런 글자가 들어 있으면 그 단어를 통째로 버린다.
영어·숫자·기호는 그대로 둔다.
"""
from __future__ import annotations

import re

# 한자, 히라가나·가타카나, 라틴 확장(베트남어 성조 글자 등)
_FOREIGN = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿Ḁ-ỿđĐơƠưƯăĂ]")


def has_foreign(text: str) -> bool:
    return bool(_FOREIGN.search(text))


class ForeignWordFilter:
    def __init__(self) -> None:
        self._word = ""
        self._dropped = False  # 방금 단어를 버렸으면 뒤따르는 공백 하나도 버려서 공백이 겹치지 않게
        self.removed: list[str] = []

    def feed(self, chunk: str) -> str:
        out: list[str] = []
        for ch in chunk:
            if ch.isspace():
                out.append(self._flush_word())
                if self._dropped and ch == " ":
                    self._dropped = False
                    continue
                self._dropped = False
                out.append(ch)
            else:
                self._word += ch
        return "".join(out)

    def _flush_word(self) -> str:
        word, self._word = self._word, ""
        if word and has_foreign(word):
            self.removed.append(word)
            self._dropped = True
            return ""
        return word

    def flush(self) -> str:
        return self._flush_word()
