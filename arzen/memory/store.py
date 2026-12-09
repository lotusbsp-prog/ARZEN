"""대화 기록 저장소 (SQLite).

사람이 읽기 위한 것이 아니라 아르젠이 기억하기 위한 저장소다.
시간은 한국 시간(KST, UTC+9) 기준으로 기록한다.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
NO_MEMORY = "없음"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    summary    TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
"""


def now_kst() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


@dataclass(frozen=True)
class StoredMessage:
    role: str
    content: str
    created_at: str


@dataclass(frozen=True)
class SearchHit:
    date: str      # YYYY-MM-DD
    kind: str      # "요약" 또는 "사용자"/"아르젠"
    text: str
    score: int
    ref: tuple[str, int] = ("", 0)  # ("message", 메시지 id) 또는 ("summary", 세션 id) — 지우기용


# 검색어 끝에 붙는 조사·어미 (막걸리를 → 막걸리)
_PARTICLES = ("에서는", "에서", "으로", "이랑", "하고", "까지", "부터", "에게", "한테", "이라", "라고",
              "을", "를", "이", "가", "은", "는", "에", "랑", "도", "의", "로", "와", "과", "야", "요")
_STOPWORDS = {"저번", "전에", "아까", "그거", "그것", "뭐였", "뭐라", "말한", "말했", "했던", "했었",
              "얘기", "이야기", "기억", "나", "내가", "너", "우리", "알려", "찾아"}


def search_terms(query: str) -> list[str]:
    terms = []
    for word in re.findall(r"[0-9A-Za-z가-힣]+", query.lower()):
        for p in _PARTICLES:
            if word.endswith(p) and len(word) - len(p) >= 2:
                word = word[: -len(p)]
                break
        stop = word in _STOPWORDS or any(word.startswith(w) for w in _STOPWORDS if len(w) >= 2)
        if len(word) >= 2 and not stop and word not in terms:
            terms.append(word)
    return terms[:6]


@dataclass(frozen=True)
class SessionSummary:
    session_id: int
    started_at: str
    summary: str


class MemoryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # 창(GUI) 버전은 여러 스레드에서 접근하므로 같은 연결을 공유하고 잠금으로 순서를 지킨다.
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.RLock()
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _exec(self, sql: str, params: tuple = (), commit: bool = False):
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall()
            if commit:
                self._conn.commit()
            return cur, rows

    # --- 세션 ---
    def start_session(self) -> int:
        cur, _ = self._exec("INSERT INTO sessions (started_at) VALUES (?)", (now_kst(),), commit=True)
        return int(cur.lastrowid)

    def end_session(self, session_id: int, summary: str) -> None:
        self._exec(
            "UPDATE sessions SET ended_at = ?, summary = ? WHERE id = ?",
            (now_kst(), summary, session_id), commit=True,
        )

    def summarized_sessions(self) -> list[tuple[int, str]]:
        """요약이 있는 (내용이 '없음'이 아닌) 세션: (id, 요약)."""
        _, rows = self._exec(
            "SELECT id, summary FROM sessions WHERE summary IS NOT NULL AND summary != '' "
            "AND summary != ? ORDER BY id", (NO_MEMORY,),
        )
        return [(r[0], r[1]) for r in rows]

    def set_summary(self, session_id: int, summary: str) -> None:
        """요약만 바꾼다 (끝난 시각은 그대로)."""
        self._exec("UPDATE sessions SET summary = ? WHERE id = ?", (summary, session_id), commit=True)

    def backup_to(self, dest: Path) -> bool:
        """DB 전체를 dest에 복사한다. 이미 있으면 건드리지 않고 False."""
        if str(self.path) == ":memory:" or dest.exists():
            return False
        with self._lock:
            target = sqlite3.connect(dest)
            try:
                self._conn.backup(target)
            finally:
                target.close()
        return True

    def delete_session_if_empty(self, session_id: int) -> bool:
        with self._lock:
            if self.message_count(session_id) > 0:
                return False
            self._exec("DELETE FROM sessions WHERE id = ?", (session_id,), commit=True)
            return True

    def pending_sessions(self, exclude: int | None = None) -> list[int]:
        """요약되지 않은 채 남은 세션 (비정상 종료 등)."""
        _, rows = self._exec(
            "SELECT id FROM sessions WHERE summary IS NULL AND id IS NOT ? ORDER BY id", (exclude,)
        )
        return [r[0] for r in rows]

    def recent_summaries(self, limit: int = 5) -> list[SessionSummary]:
        """최근 요약을 오래된 것 → 최신 순으로 반환."""
        _, rows = self._exec(
            "SELECT id, started_at, summary FROM sessions "
            "WHERE summary IS NOT NULL AND summary != '' AND summary != ? "
            "ORDER BY id DESC LIMIT ?",
            (NO_MEMORY, limit),
        )
        return [SessionSummary(r[0], r[1], r[2]) for r in reversed(rows)]

    # --- 메시지 ---
    def add_message(self, session_id: int, role: str, content: str) -> None:
        self._exec(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now_kst()), commit=True,
        )

    def messages(self, session_id: int) -> list[StoredMessage]:
        _, rows = self._exec(
            "SELECT role, content, created_at FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        )
        return [StoredMessage(*r) for r in rows]

    def search(self, query: str, limit: int = 8, exclude_session: int | None = None,
               skip_question=None) -> list[SearchHit]:
        """모든 대화와 요약에서 검색어가 많이 들어간 순서(같으면 최근 순)로 찾는다.
        skip_question(text)->bool: 이 함수에 걸리는 사용자 질문(예: "스키 얘기 했었나?")과
        그 바로 다음 아르젠 답변은 결과에서 뺀다. 물어본 것 자체는 그 일이 있었다는 증거가 아니라서."""
        terms = search_terms(query)
        if not terms:
            return []
        like = " OR ".join(["{col} LIKE ?"] * len(terms))
        params = [f"%{t}%" for t in terms]
        _, msg_rows = self._exec(
            "SELECT m.created_at, m.role, m.content, m.id, m.session_id FROM messages m "
            f"WHERE m.session_id IS NOT ? AND ({like.format(col='m.content')}) ORDER BY m.id DESC LIMIT 200",
            (exclude_session, *params),
        )
        _, sum_rows = self._exec(
            "SELECT started_at, summary, id FROM sessions "
            f"WHERE summary IS NOT NULL AND summary != ? AND ({like.format(col='summary')}) ORDER BY id DESC LIMIT 50",
            (NO_MEMORY, *params),
        )
        names = {"user": "사용자", "assistant": "아르젠"}
        skipped: set[int] = set()
        if skip_question:
            _, questions = self._exec(
                "SELECT id, content FROM messages WHERE role = 'user' AND session_id IS NOT ?", (exclude_session,))
            for qid, content in questions:
                if skip_question(content):
                    skipped |= {qid, qid + 1}  # 질문과 바로 다음 답변
        hits: list[tuple[int, int, SearchHit]] = []
        for created, role, content, mid, _sid in msg_rows:
            if mid in skipped:
                continue
            score = sum(content.lower().count(t) for t in terms)
            hits.append((score, mid, SearchHit(created[:10], names.get(role, role), content[:200], score,
                                               ("message", mid))))
        for started, summary, sid in sum_rows:
            score = sum(summary.lower().count(t) for t in terms) + 1  # 요약은 정리된 정보라 약간 우선
            hits.append((score, sid * 10**6, SearchHit(started[:10], "요약", summary[:300], score,
                                                       ("summary", sid))))
        hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
        return [h[2] for h in hits[:limit]]

    def forget(self, message_ids: list[int], summary_session_ids: list[int]) -> tuple[int, int]:
        """대화 메시지를 지우고, 세션 요약은 '없음'으로 바꾼다. (지운 메시지 수, 비운 요약 수)"""
        with self._lock:
            removed = cleared = 0
            for mid in message_ids:
                cur = self._conn.execute("DELETE FROM messages WHERE id = ?", (mid,))
                removed += cur.rowcount
            for sid in summary_session_ids:
                cur = self._conn.execute(
                    "UPDATE sessions SET summary = ? WHERE id = ? AND summary IS NOT NULL", (NO_MEMORY, sid))
                cleared += cur.rowcount
            self._conn.commit()
        return removed, cleared

    def message_count(self, session_id: int) -> int:
        _, rows = self._exec("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,))
        return rows[0][0]
