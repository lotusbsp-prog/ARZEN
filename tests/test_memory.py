"""메모리 모듈 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from arzen.chat import Conversation
from arzen.llm import LLMBackend, LLMError
from arzen.memory import MemoryManager, MemoryStore
from arzen.memory.store import NO_MEMORY


class ScriptedBackend(LLMBackend):
    """요약 요청이면 summary를, 아니면 reply를 돌려준다."""

    def __init__(self, summary="- 사용자는 막걸리를 만들고 있다", reply="네, 알겠어요.", fail=False):
        self.summary = summary
        self.reply = reply
        self.fail = fail
        self.calls = []

    def stream_chat(self, messages):
        self.calls.append(list(messages))
        if self.fail:
            raise LLMError("서버 꺼짐")
        is_summary = "장기 기억으로 저장" in messages[0].content
        yield self.summary if is_summary else self.reply


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.tmp.name) / "sub" / "arzen.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_creates_folder_and_saves(self):
        sid = self.store.start_session()
        self.store.add_message(sid, "user", "안녕하세요")
        msgs = self.store.messages(sid)
        self.assertEqual(msgs[0].content, "안녕하세요")
        self.assertIn("+09:00", msgs[0].created_at)  # 한국 시간

    def test_pending_and_recent(self):
        a = self.store.start_session()
        b = self.store.start_session()
        self.assertEqual(self.store.pending_sessions(), [a, b])
        self.store.end_session(a, "- 요약 A")
        self.store.end_session(b, NO_MEMORY)
        self.assertEqual(self.store.pending_sessions(), [])
        recent = self.store.recent_summaries()
        self.assertEqual([s.summary for s in recent], ["- 요약 A"])  # '없음' 제외

    def test_persists_after_reopen(self):
        path = Path(self.tmp.name) / "p.db"
        s1 = MemoryStore(path)
        sid = s1.start_session()
        s1.end_session(sid, "- 기억")
        s1.close()
        s2 = MemoryStore(path)
        self.assertEqual(s2.recent_summaries()[0].summary, "- 기억")
        s2.close()


class ManagerTest(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(":memory:")

    def test_full_cycle(self):
        backend = ScriptedBackend()
        mgr = MemoryManager(self.store, backend)
        mgr.begin()
        conv = Conversation(backend, "시스템", on_message=mgr.record)
        conv.ask("나 막걸리 만들고 있어")
        mgr.finish()

        mgr2 = MemoryManager(self.store, backend)
        mgr2.begin()
        context = mgr2.build_context()
        self.assertIn("막걸리", context)

        conv2 = Conversation(backend, "시스템", memory_context=context)
        conv2.ask("기억나?")
        system = backend.calls[-1][0].content
        self.assertIn("[이전 대화 기억]", system)
        self.assertIn("막걸리", system)

    def test_empty_session_not_saved(self):
        mgr = MemoryManager(self.store, ScriptedBackend())
        mgr.begin()
        mgr.finish()
        self.assertEqual(self.store.recent_summaries(), [])
        self.assertEqual(self.store.pending_sessions(), [])

    def test_crash_recovered_next_start(self):
        backend = ScriptedBackend()
        mgr = MemoryManager(self.store, backend)
        mgr.begin()
        mgr.record("user", "요즘 막걸리를 만들고 있어")
        mgr.record("assistant", "답")
        # finish() 없이 종료 (비정상 종료 가정)
        mgr2 = MemoryManager(self.store, backend)
        processed = mgr2.begin()
        self.assertEqual(processed, 1)
        self.assertEqual(len(self.store.recent_summaries()), 1)

    def test_finish_failure_keeps_pending(self):
        mgr = MemoryManager(self.store, ScriptedBackend(fail=True))
        mgr.begin()
        mgr.record("user", "질문")
        with self.assertRaises(LLMError):
            mgr.finish()
        self.assertEqual(len(self.store.pending_sessions()), 1)

    def test_context_limit_keeps_newest(self):
        for i in range(5):
            sid = self.store.start_session()
            self.store.end_session(sid, f"- 기억{i} " + "가" * 100)
        mgr = MemoryManager(self.store, ScriptedBackend(), context_max_chars=300)
        context = mgr.build_context()
        self.assertIn("기억4", context)
        self.assertNotIn("기억0", context)
        self.assertLessEqual(len(context), 300 + 10)

    def test_failed_answer_not_recorded(self):
        mgr = MemoryManager(self.store, ScriptedBackend())
        mgr.begin()
        conv = Conversation(ScriptedBackend(fail=True), "시스템", on_message=mgr.record)
        with self.assertRaises(LLMError):
            conv.ask("질문")
        self.assertEqual(self.store.message_count(mgr.session_id), 0)


if __name__ == "__main__":
    unittest.main()


class SummaryCleanTest(unittest.TestCase):
    """세션 12 사례: 근거 없는 요약·추측 요약이 저장되지 않아야 한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.tmp.name) / "arzen.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_clean_summary_rules(self):
        from arzen.memory.manager import clean_summary
        transcript = "사용자: 메모장 켜줘\n아르젠: 메모장을 실행했어요."
        raw = ("- 사용자가 메모장에서 something을 쓴 적이 있다\n"
               "- 사용자가 스키에 대해 이야기했을 수 있다\n"
               "- 사용자가 메모장을 실행했다\n"
               "- 用户 메모장")
        self.assertEqual(clean_summary(raw, transcript), "- 사용자가 메모장을 실행했다")
        self.assertEqual(clean_summary("없음", transcript), NO_MEMORY)
        self.assertEqual(clean_summary("- 사용자가 스키를 탔다", transcript), NO_MEMORY)

    def test_recall_exchange_excluded(self):
        from arzen.assistant import is_recall_question
        backend = ScriptedBackend(summary="- 사용자가 스키에 대해 이야기했다")
        mgr = MemoryManager(self.store, backend, skip_question=is_recall_question)
        mgr.begin()
        mgr.record("user", "내가 스키 얘기 했었나?")
        mgr.record("assistant", "스키 얘기는 기억에 없어요.")
        mgr.finish()
        self.assertEqual(backend.calls, [])          # 요약할 재료가 없어 모델 호출 안 함
        self.assertEqual(self.store.recent_summaries(), [])

    def test_recall_removed_from_transcript(self):
        from arzen.assistant import is_recall_question
        backend = ScriptedBackend(summary="- 사용자는 막걸리를 만들고 있다\n- 사용자가 스키 이야기를 했다")
        mgr = MemoryManager(self.store, backend, skip_question=is_recall_question)
        mgr.begin()
        mgr.record("user", "스키 얘기 했었나?")
        mgr.record("assistant", "스키 이야기는 없었어요.")
        mgr.record("user", "요즘 막걸리를 만들고 있어")
        mgr.record("assistant", "좋네요.")
        mgr.finish()
        sent = backend.calls[0][1].content
        self.assertNotIn("스키", sent)
        self.assertEqual([x.summary for x in self.store.recent_summaries()],
                         ["- 사용자는 막걸리를 만들고 있다"])


class RefilterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = MemoryStore(Path(self.tmp.name) / "arzen.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def add(self, msgs, summary):
        sid = self.store.start_session()
        for role, text in msgs:
            self.store.add_message(sid, role, text)
        self.store.end_session(sid, summary)
        return sid

    def test_old_summaries_cleaned_once_with_backup(self):
        from arzen.assistant import is_recall_question
        bad = self.add([("user", "메모장 켜줘"), ("assistant", "메모장을 실행했어요.")],
                       "- 사용자가 메모장을 실행했다  \n- 사용자가 스키에 대해 이야기했을 수 있음")
        good = self.add([("user", "요즘 막걸리를 만들고 있어")], "- 사용자는 막걸리를 만들고 있다")
        recall = self.add([("user", "스키 얘기 했었나?"), ("assistant", "기억에 없어요.")],
                          "- 사용자가 스키 얘기를 했다")
        self.add([("user", "ㅎㅇ")], NO_MEMORY)
        mgr = MemoryManager(self.store, ScriptedBackend(fail=True), skip_question=is_recall_question)

        self.assertEqual(mgr.refilter_summaries(), 2)           # 엔진 없이 동작 (fail 백엔드)
        got = {s.session_id: s.summary for s in self.store.recent_summaries(10)}
        self.assertEqual(got[bad], "- 사용자가 메모장을 실행했다")
        self.assertEqual(got[good], "- 사용자는 막걸리를 만들고 있다")
        self.assertNotIn(recall, got)                           # 기억 질문뿐이던 세션 → '없음'
        backup = Path(self.tmp.name) / "arzen.before-cleanup.db"
        self.assertTrue(backup.exists())
        old = MemoryStore(backup)
        self.assertIn("스키", dict(old.summarized_sessions())[bad])  # 백업엔 원래 요약
        old.close()

        self.assertEqual(mgr.refilter_summaries(), 0)           # 두 번째부터는 바뀔 게 없음
