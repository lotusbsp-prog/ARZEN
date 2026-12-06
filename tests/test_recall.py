"""기억 검색 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import unittest

from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Planner
from arzen.core.planner import PLANNER_PROMPT
from arzen.llm import LLMBackend
from arzen.memory import MemoryStore
from arzen.memory.store import search_terms
from tests.test_actions import ScriptedPlanner, plan_of


def filled_store() -> MemoryStore:
    s = MemoryStore(":memory:")
    a = s.start_session()
    s.add_message(a, "user", "나 요즘 막걸리 만들고 있어. 발효통 샀어")
    s.add_message(a, "assistant", "좋네요! 막걸리는 발효 온도가 중요해요.")
    s.end_session(a, "- 사용자는 수제 막걸리를 만들고 있다")
    b = s.start_session()
    s.add_message(b, "user", "웹프 과제 마감이 금요일이야")
    s.end_session(b, "- 웹프로그래밍 과제 마감은 금요일")
    return s


class SearchTest(unittest.TestCase):
    def test_terms(self):
        self.assertEqual(search_terms("저번에 내가 막걸리를 얘기한 거 뭐였지?"), ["막걸리"])
        self.assertEqual(search_terms("나무 심었던 거 기억나?"), ["나무", "심었던"])
        self.assertEqual(search_terms("웹프 과제 마감"), ["웹프", "과제", "마감"])
        self.assertEqual(search_terms("그거 뭐였지"), [])

    def test_search_ranks_and_includes_summary(self):
        s = filled_store()
        hits = s.search("막걸리를")
        self.assertTrue(hits)
        self.assertTrue(all("막걸리" in h.text for h in hits))
        self.assertIn("요약", [h.kind for h in hits])
        self.assertEqual(s.search("과제 마감")[0].text, "- 웹프로그래밍 과제 마감은 금요일")
        self.assertEqual(s.search("스키"), [])

    def test_exclude_current_session(self):
        s = filled_store()
        cur = s.start_session()
        s.add_message(cur, "user", "막걸리 막걸리 막걸리")
        self.assertFalse(any(h.text == "막걸리 막걸리 막걸리" for h in s.search("막걸리", exclude_session=cur)))


class RecordingBackend(LLMBackend):
    def __init__(self):
        self.sent = []

    def stream_chat(self, messages):
        self.sent.append(messages)
        yield "막걸리 만든다고 하셨어요."


class RecallFlowTest(unittest.TestCase):
    def make(self, store):
        out = []
        backend = RecordingBackend()
        conv = Conversation(backend, "시스템")
        planner = ScriptedPlanner({
            "저번에 막걸리 얘기 뭐였지": plan_of(("memory.search", {"query": "막걸리"})),
            "스키 얘기 했었나": plan_of(("memory.search", {"query": "스키"})),
        })
        a = Assistant(conv, planner, None, write=lambda *x, **k: out.append("".join(map(str, x))),
                      memory_search=lambda q: store.search(q))
        return a, conv, backend, out

    def test_recall_injects_context_but_history_keeps_question(self):
        a, conv, backend, out = self.make(filled_store())
        a.handle("저번에 막걸리 얘기 뭐였지")
        sent_user = backend.sent[-1][-1].content
        self.assertIn("예전 대화 기록에서 찾은 내용", sent_user)
        self.assertIn("수제 막걸리", sent_user)
        self.assertTrue(sent_user.endswith("저번에 막걸리 얘기 뭐였지"))
        self.assertEqual(conv.history[-2].content, "저번에 막걸리 얘기 뭐였지")  # 기록엔 원래 질문만
        self.assertIn("막걸리 만든다고", "".join(out))

    def test_not_found_says_so(self):
        a, _, backend, _ = self.make(filled_store())
        a.handle("스키 얘기 했었나")
        self.assertIn("찾지 못했다", backend.sent[-1][-1].content)

    def test_planner_switch(self):
        self.assertNotIn("memory.search", PLANNER_PROMPT)

        class JB(LLMBackend):
            def stream_chat(self, m):
                yield ""

            def chat_json(self, m, s):
                self.sys = m[0].content
                return {"type": "action", "actions": [{"tool": "memory.search", "args": {"query": "막걸리"}}]}

        b = JB()
        self.assertEqual(Planner(b, memory=True).plan("막걸리 뭐였지").kind, "action")
        self.assertIn("memory.search", b.sys)
        self.assertEqual(Planner(b, memory=False).plan("막걸리 뭐였지").kind, "chat")


if __name__ == "__main__":
    unittest.main()


class RuleAndFilterTest(unittest.TestCase):
    def test_recall_rule(self):
        from arzen.assistant import is_recall_question
        for t in ["메모장 켰던 적 있어?", "스키 얘기 했었나?", "저번에 내가 막걸리 얘기한 거 뭐였지?",
                  "과제 마감 언제라고 했지?", "그거 기억나?"]:
            self.assertTrue(is_recall_question(t), t)
        for t in ["크롬 켜줘", "다운로드에서 제일 큰 파일 알려줘", "전에 만든 기능 실행해", "이전 곡",
                  "할 일 뭐 있어", "기억 찾기 기능 만들어"]:
            self.assertFalse(is_recall_question(t), t)

    def test_recall_skips_planner(self):
        class Boom:
            def plan(self, *a, **k):
                raise AssertionError("분류기를 거치면 안 됨")
        backend = RecordingBackend()
        a = Assistant(Conversation(backend, "s"), Boom(), None, write=lambda *x, **k: None,
                      memory_search=lambda q: filled_store().search(q))
        a.handle("메모장 켰던 적 있어?")
        self.assertIn("[질문]", backend.sent[-1][-1].content)

    def test_foreign_words_removed_from_answer_and_history(self):
        class Mixed(LLMBackend):
            def stream_chat(self, messages):
                yield from ["12월 1일에 ", "이야기했어요. bạn", "当时 막걸리를 ", "만들고 계셨어요. Python OK"]
        conv = Conversation(Mixed(), "s")
        answer = conv.ask("막걸리?")
        self.assertEqual(answer, "12월 1일에 이야기했어요. 막걸리를 만들고 계셨어요. Python OK")
        self.assertEqual(conv.history[-1].content, answer)
        conv_off = Conversation(Mixed(), "s", korean_only=False)
        self.assertIn("当时", conv_off.ask("x"))


class SkipRecallQuestionsTest(unittest.TestCase):
    def test_previous_recall_questions_not_evidence(self):
        from arzen.assistant import is_recall_question
        s = filled_store()
        old = s.start_session()
        s.add_message(old, "user", "스키 얘기 했었나?")
        s.add_message(old, "assistant", "스키에 대해 이야기했을 수 있어요.")
        s.add_message(old, "user", "스키장 가고 싶다")  # 기억 질문이 아닌 진짜 이야기
        s.add_message(old, "assistant", "좋네요!")
        self.assertEqual(len(s.search("스키")), 3)
        hits = s.search("스키", skip_question=is_recall_question)
        self.assertEqual([h.text for h in hits], ["스키장 가고 싶다"])
        self.assertEqual(s.search("메모장", skip_question=is_recall_question), [])


class ForgetTest(unittest.TestCase):
    def make(self):
        from arzen.actions import ActionEngine
        from arzen.memory import MemoryManager
        from tests.test_actions import FakeOps

        store = filled_store()
        old = store.start_session()
        store.add_message(old, "user", "스키 얘기 했었나?")
        store.add_message(old, "assistant", "스키에 대해 이야기했을 수 있어요.")
        store.end_session(old, "- 사용자가 스키에 대해 이야기했을 수 있다")
        mgr = MemoryManager(store, RecordingBackend())
        mgr.begin()
        store.add_message(mgr.session_id, "user", "지금 스키 얘기 중")  # 현재 대화는 지우면 안 됨
        engine = ActionEngine(FakeOps(), memory=mgr)
        out = []
        planner = ScriptedPlanner({
            "스키 기억 지워": plan_of(("memory.forget", {"query": "스키"})),
            "없는거 지워": plan_of(("memory.forget", {"query": "에베레스트"})),
        })
        a = Assistant(Conversation(RecordingBackend(), "s"), planner, engine,
                      write=lambda *x, **k: out.append("".join(map(str, x))),
                      memory_search=lambda q: store.search(q, exclude_session=mgr.session_id))
        return a, store, mgr, out

    def test_forget_flow(self):
        a, store, mgr, out = self.make()
        a.handle("스키 기억 지워")
        self.assertIsNotNone(a.pending)                   # 승인 필요
        self.assertIn("스키에 대해 이야기했을 수 있다", out[-1])  # 지울 목록 표시
        self.assertNotIn("지금 스키 얘기 중", out[-1])       # 현재 대화 제외
        a.handle("응")
        self.assertIn("대화 2건 삭제, 요약 1건 비움", out[-1])
        self.assertEqual(store.search("스키", exclude_session=mgr.session_id), [])
        self.assertEqual(store.message_count(mgr.session_id), 1)  # 현재 대화 그대로
        self.assertTrue(store.search("막걸리"))                  # 다른 기억 그대로

    def test_nothing_to_forget(self):
        a, _, _, out = self.make()
        a.handle("없는거 지워")
        self.assertIsNone(a.pending)
        self.assertIn("기억이 없어요", out[-1])

    def test_targets_changed_after_request(self):
        a, store, _, out = self.make()
        a.handle("스키 기억 지워")
        s = store.start_session()
        store.add_message(s, "user", "스키 타러 가자")  # 승인 대기 중 새 기억이 생김
        a.handle("응")
        self.assertIn("대상이 바뀌어서", out[-1])
        self.assertTrue(store.search("스키"))

    def test_forget_request_not_treated_as_recall(self):
        from arzen.assistant import is_recall_question
        self.assertFalse(is_recall_question("저번에 스키 얘기한 거 지워"))
        self.assertTrue(is_recall_question("저번에 스키 얘기한 거 뭐였지"))
