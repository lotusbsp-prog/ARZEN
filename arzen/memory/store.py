"""대화 기록 저장소 (SQLite).

사람이 읽기 위한 것이 아니라 아르젠이 기억하기 위한 저장소다.
시간은 한국 시간(KST, UTC+9) 기준으로 기록한다.
"""
from __future__ import annotations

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

    def message_count(self, session_id: int) -> int:
        _, rows = self._exec("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,))
        return rows[0][0]
