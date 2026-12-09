"""기능 자체 점검: 실제 Windows에서만 확인할 수 있는 기능을 한 번에 돌려 본다.

실행: scripts\\selftest.bat  (설치 점검 check.py 다음에 이어서 실행됨)
- 아무것도 지우거나 실행하지 않는다. 클립보드는 원래 내용을 되돌려 놓는다.
- 기억 DB는 복사본으로만 확인한다 (원본은 건드리지 않음).
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from typing import Callable

from .doctor import FAIL, OK, WARN, Check

CLIP_TEST = "ARZEN 점검 ✓ 한글·English·123"
TEST_HOTKEY = "ctrl+alt+shift+f11"  # 아르젠 단축키와 겹치지 않는 점검용 조합


def _safe(title: str, fn: Callable[[], Check | list[Check]]) -> list[Check]:
    try:
        result = fn()
    except Exception as e:  # 점검 하나가 터져도 나머지는 계속
        return [Check(FAIL, title, f"오류: {e}")]
    return result if isinstance(result, list) else [result]


def check_clipboard(ops) -> Check:
    original = ops.get_clipboard()
    try:
        ops.set_clipboard(CLIP_TEST)
        got = ops.get_clipboard()
    finally:
        if original:
            ops.set_clipboard(original)  # 원래 복사해 둔 글 되돌리기
    if got != CLIP_TEST:
        return Check(FAIL, "클립보드", f"쓴 글과 읽은 글이 달라요: {got!r}")
    note = " (원래 내용 복구함)" if original else " (원래 비어 있었음 → 점검 글이 남아 있어요)"
    return Check(OK, "클립보드", "한글 쓰기·읽기 정상" + note)


def check_stats(ops) -> list[Check]:
    from .actions.engine import format_stats
    stats = ops.system_stats()
    checks = []
    for key, title in (("cpu", "CPU 사용률"), ("mem_total", "메모리"), ("disks", "디스크")):
        if key not in stats or not stats[key]:
            checks.append(Check(FAIL, f"상태: {title}", "읽지 못했어요"))
    if not checks:
        checks.append(Check(OK, "컴퓨터 상태", "CPU·메모리·디스크 읽기 정상"))
    text = format_stats(stats)
    checks.append(Check(OK, "  (측정값)", text.replace("\n", " | ")))
    return checks


def check_hotkey(listener_cls) -> Check:
    listener = listener_cls(TEST_HOTKEY, lambda: None)
    ok = listener.start()
    listener.stop()
    if ok:
        return Check(OK, "전역 단축키", "등록·해제 정상")
    return Check(FAIL, "전역 단축키", listener.error or "등록 실패")


def check_startup(startup_dir: Path | None) -> Check:
    if startup_dir is None:
        return Check(WARN, "자동 실행", "시작프로그램 폴더를 찾지 못했어요")
    if (startup_dir / "ARZEN.lnk").exists():
        return Check(OK, "자동 실행", "켜져 있음 (끄기: scripts\\startup_off.bat)")
    return Check(OK, "자동 실행", "꺼져 있음 (켜기: scripts\\startup_on.bat)")


def check_memory(db: Path) -> list[Check]:
    """원본 DB를 임시 폴더에 복사해서 요약 정리·기억 검색을 확인한다."""
    from .assistant import is_recall_question
    from .memory import MemoryManager, MemoryStore
    if not db.exists():
        return [Check(WARN, "기억", f"아직 기억 DB가 없어요: {db}")]
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "arzen.db"
        src = sqlite3.connect(db)
        dst = sqlite3.connect(copy)
        try:
            src.backup(dst)  # 아르젠이 켜져 있어도 안전하게 복사
        finally:
            src.close()
            dst.close()
        store = MemoryStore(copy)
        try:
            sessions = len(store.summarized_sessions())
            pending = MemoryManager(store, None, skip_question=is_recall_question).refilter_summaries()
            hits = store.search("스키", skip_question=is_recall_question)
        finally:
            store.close()
    checks = [Check(OK, "기억", f"요약 있는 대화 {sessions}개")]
    if pending:
        checks.append(Check(WARN, "기억 요약 정리", f"정리 안 된 요약 {pending}개 → 아르젠을 다시 켜면 정리돼요"))
    else:
        checks.append(Check(OK, "기억 요약 정리", "모두 새 규칙으로 정리됨"))
    if hits:
        sample = hits[0].text.replace("\n", " ")[:40]
        checks.append(Check(WARN, "기억: '스키'", f"아직 {len(hits)}건 남음 (예: {sample}) → '스키 얘기한 기억 지워'"))
    else:
        checks.append(Check(OK, "기억: '스키'", "근거 없는 기억 없음" + (" (정리 후 기준)" if pending else "")))
    return checks


def check_briefing(todo_path: Path) -> Check:
    from .actions import ActionEngine
    from .actions.system_ops import SystemOps

    class _NoOps(SystemOps):  # 브리핑은 OS 호출이 필요 없다
        def start(self, target, args=()): ...
        def open_url(self, url): ...
        def kill(self, image_name): return False
        def list_processes(self): return []
        def shortcuts(self): return []

    text = ActionEngine(_NoOps(), todo_path=todo_path).briefing()
    return Check(OK, "브리핑", text.replace("\n", " | "))


def startup_folder() -> Path | None:
    import os
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    folder = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return folder if folder.is_dir() else None


def run_selftest(root: Path) -> list[Check]:
    from .actions.system_ops import OpsError, default_ops
    from .config import load_settings
    from .hotkey import HotkeyListener
    from .shared import resolve_paths

    checks: list[Check] = []
    try:
        ops = default_ops()
    except OpsError as e:
        return [Check(FAIL, "Windows 기능", str(e))]
    checks += _safe("클립보드", lambda: check_clipboard(ops))
    checks += _safe("컴퓨터 상태", lambda: check_stats(ops))
    checks += _safe("전역 단축키", lambda: check_hotkey(HotkeyListener))
    checks += _safe("자동 실행", lambda: check_startup(startup_folder()))
    settings = load_settings(root / "config.json")
    try:
        paths = resolve_paths(root, settings.data_dir)
    except ValueError:
        paths = resolve_paths(root, "data")
    checks += _safe("기억", lambda: check_memory(paths.memory_db))
    checks += _safe("브리핑", lambda: check_briefing(paths.todos))
    return checks


def report(checks: list[Check]) -> str:
    width = max(len(c.title) for c in checks) + 2
    lines = [f"{c.status} {c.title.ljust(width)}{c.detail}" for c in checks]
    fails = sum(c.status == FAIL for c in checks)
    summary = f"❌ 문제 {fails}개 — 이 화면을 캡처해서 보내 주세요" if fails else "✅ 기능 점검 끝"
    return "\n".join(["", "아르젠 기능 점검", "-" * 40, *lines, "-" * 40, summary])

