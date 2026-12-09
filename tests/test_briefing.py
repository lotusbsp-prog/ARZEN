"""오늘 브리핑: 날짜, 남은 할 일, 알람."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from arzen.actions import ActionEngine
from arzen.app import Session
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.config import Settings
from arzen.controller import ChatController
from arzen.core.planner import PLANNER_PROMPT
from arzen.memory.store import KST
from tests.test_actions import EchoBackend, FakeOps, plan_of
from tests.test_gui_backend import FakeServer, HealthBackend, drain

NOW = datetime(2026, 12, 9, 23, 44, tzinfo=KST)  # 수요일


class BriefingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = ActionEngine(FakeOps(), todo_path=Path(self.tmp.name) / "todos.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty(self):
        text = self.engine.briefing(NOW)
        self.assertEqual(text, "12월 9일 (수) 오후 11시 44분\n남은 할 일은 없어요.")

    def test_todos_and_timers(self):
        for t in ["웹프 과제", "막걸리 거르기", "a", "b", "c", "d"]:
            self.engine.todos.add(t)
        self.engine.todos.mark_done("3")
        self.engine.timers._start_timer = lambda s, fn: None
        self.engine.timers.clock = lambda: NOW
        self.engine.timers.add("10분", None, "라면")
        text = self.engine.briefing(NOW)
        self.assertIn("남은 할 일 5개: 1. 웹프 과제, 2. 막걸리 거르기, 4. b, 5. c, 6. d", text)
        self.assertNotIn("3. a", text)                       # 완료한 건 빼고
        self.assertIn("알람 1개 · 다음:", text)
        self.assertIn("라면", text)

    def test_more_than_five(self):
        for i in range(7):
            self.engine.todos.add(f"일{i}")
        self.assertIn("외 2개", self.engine.briefing(NOW))

    def test_tool(self):
        self.assertIn("system.briefing", PLANNER_PROMPT)
        report = self.engine.run(plan_of(("system.briefing", {})), None)
        self.assertTrue(report.results[0].ok)
        self.assertIn("남은 할 일", report.results[0].message)


class ControllerBriefingTest(unittest.TestCase):
    def make(self, briefing=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        engine = ActionEngine(FakeOps(), todo_path=Path(tmp.name) / "todos.json")
        engine.todos.add("웹프 과제")

        def factory(settings, root, backend, write, notify, **kw):
            return Session(Assistant(Conversation(EchoBackend(), "s"), None, engine, write=write), None)

        ctl = ChatController(Settings(warmup=False, briefing=briefing, engine_idle_minutes=0), Path("."),
                             session_factory=factory, server=FakeServer(), backend=HealthBackend(),
                             power_check=lambda: None, power_label=lambda: None)
        return ctl

    def test_once_per_day(self):
        ctl = self.make()
        ctl.start().join()
        texts = [v for k, v in drain(ctl.events) if k == "text" and v.startswith("[브리핑]")]
        self.assertEqual(len(texts), 1)
        self.assertIn("· 남은 할 일 1개: 1. 웹프 과제", texts[0])
        self.assertFalse(ctl.brief_if_new_day())             # 같은 날 다시 부르면 안 보여 줌
        tomorrow = (datetime.now(KST) + timedelta(days=1)).date().isoformat()
        self.assertTrue(ctl.brief_if_new_day(tomorrow))      # 날짜 바뀐 뒤 처음 부르면 보여 줌

    def test_can_turn_off(self):
        ctl = self.make(briefing=False)
        ctl.start().join()
        self.assertFalse(any(k == "text" and v.startswith("[브리핑]") for k, v in drain(ctl.events)))


if __name__ == "__main__":
    unittest.main()
