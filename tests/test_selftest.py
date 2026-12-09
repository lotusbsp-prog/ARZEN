"""기능 자체 점검(selftest) 테스트: 가짜 OS로 점검 로직만 확인."""
import tempfile
import unittest
from pathlib import Path

from arzen.doctor import FAIL, OK, WARN
from arzen.memory import MemoryStore
from arzen import selftest
from tests.test_clipboard import ClipOps
from tests.test_system_info import StatsOps


class BrokenClip(ClipOps):
    def get_clipboard(self):
        return "깨짐" if self.clip == selftest.CLIP_TEST else self.clip


class FakeListener:
    def __init__(self, hotkey, cb, ok=True):
        self.ok, self.error = ok, None if ok else "등록 실패(테스트)"
        self.stopped = False

    def start(self):
        return self.ok

    def stop(self):
        self.stopped = True


class SelftestTest(unittest.TestCase):
    def test_clipboard_restores_original(self):
        ops = ClipOps("원래 복사한 글")
        c = selftest.check_clipboard(ops)
        self.assertEqual(c.status, OK)
        self.assertEqual(ops.clip, "원래 복사한 글")
        self.assertEqual(selftest.check_clipboard(BrokenClip("x")).status, FAIL)

    def test_stats(self):
        checks = selftest.check_stats(StatsOps())
        self.assertEqual(checks[0].status, OK)
        self.assertIn("CPU 사용률: 23%", checks[-1].detail)

    def test_hotkey(self):
        self.assertEqual(selftest.check_hotkey(FakeListener).status, OK)
        bad = selftest.check_hotkey(lambda h, cb: FakeListener(h, cb, ok=False))
        self.assertEqual(bad.status, FAIL)

    def test_memory_uses_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "arzen.db"
            store = MemoryStore(db)
            sid = store.start_session()
            store.add_message(sid, "user", "스키 얘기 했었나?")
            store.add_message(sid, "assistant", "기억에 없어요.")
            store.end_session(sid, "- 사용자가 스키에 대해 이야기했을 수 있음")
            store.close()
            checks = selftest.check_memory(db)
            by = {c.title: c for c in checks}
            self.assertEqual(by["기억 요약 정리"].status, WARN)       # 정리 필요 → 알려만 줌
            self.assertEqual(by["기억: '스키'"].status, OK)          # 기억 질문은 근거에서 제외
            again = MemoryStore(db)                                   # 원본은 그대로
            self.assertIn("스키", dict(again.summarized_sessions())[sid])
            again.close()
            self.assertFalse((Path(tmp) / "arzen.before-cleanup.db").exists())
        self.assertEqual(selftest.check_memory(Path("/없는/경로.db"))[0].status, WARN)

    def test_briefing_and_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("할 일", selftest.check_briefing(Path(tmp) / "todos.json").detail)
            self.assertIn("꺼져 있음", selftest.check_startup(Path(tmp)).detail)
            (Path(tmp) / "ARZEN.lnk").write_text("")
            self.assertIn("켜져 있음", selftest.check_startup(Path(tmp)).detail)
        self.assertEqual(selftest.check_startup(None).status, WARN)

    def test_one_failure_does_not_stop_others(self):
        def boom():
            raise RuntimeError("터짐")
        self.assertEqual(selftest._safe("x", boom)[0].status, FAIL)
        self.assertIn("문제 1개", selftest.report([selftest._safe("x", boom)[0]]))


if __name__ == "__main__":
    unittest.main()
