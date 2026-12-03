"""미디어 조작·할 일 목록 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from arzen.actions import ActionEngine, OpsError
from arzen.actions.todos import TodoStore
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Risk
from arzen.security import fingerprint, needs_approval
from tests.test_actions import EchoBackend, FakeOps, ScriptedPlanner, plan_of


class MediaOps(FakeOps):
    def __init__(self):
        super().__init__()
        self.media = []

    def media_key(self, action):
        self.media.append(action)


class MediaTest(unittest.TestCase):
    def test_keys(self):
        ops = MediaOps()
        engine = ActionEngine(ops)
        for action in ["play_pause", "next", "prev", "다음"]:
            report = engine.run(plan_of(("media.control", {"action": action})), None)
            self.assertTrue(report.ok, report.describe())
        self.assertEqual(ops.media, ["play_pause", "next", "prev", "next"])
        self.assertFalse(engine.run(plan_of(("media.control", {"action": "rewind"})), None).ok)


class TodoStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "data" / "todos.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_done_list_persist(self):
        s = TodoStore(self.path)
        self.assertIn("1번", s.add("웹프 과제 제출"))
        s.add("  검도   훈련  ")
        s.mark_done("2")
        text = s.list()
        self.assertIn("할 일 1개 (완료 1개)", text)
        self.assertIn("□ 1. 웹프 과제 제출", text)
        self.assertIn("✔ 2. 검도 훈련", text)
        again = TodoStore(self.path)  # 다시 열어도 남아 있음
        self.assertEqual(again.list(), text)
        self.assertIn("3번", again.add("새 항목"))  # 번호 이어짐
        self.assertFalse(self.path.with_suffix(".tmp").exists())

    def test_select(self):
        s = TodoStore()
        for t in ["a", "b", "c"]:
            s.add(t)
        s.mark_done("1, 3")
        self.assertEqual([i.id for i in s.select_for_delete("done")], [1, 3])
        self.assertEqual([i.id for i in s.select_for_delete("all")], [1, 2, 3])
        self.assertEqual([i.id for i in s.select_for_delete("2번")], [2])
        for bad in ["9", "", "아무거나"]:
            with self.assertRaises(OpsError, msg=bad):
                s.select_for_delete(bad)
        with self.assertRaises(OpsError):
            s.mark_done("done")  # 완료 표시는 그룹 지정 불가

    def test_broken_file(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{깨짐", encoding="utf-8")
        s = TodoStore(self.path)
        self.assertIn("손상", s.load_warning)
        self.assertEqual(s.list(), "할 일이 없어요.")
        self.assertEqual(len(list(self.path.parent.glob("todos.broken-*.json"))), 1)
        s.add("새로 시작")
        self.assertIn("새로 시작", TodoStore(self.path).list())


class TodoFlowTest(unittest.TestCase):
    def setUp(self):
        self.out = []
        self.engine = ActionEngine(FakeOps())
        planner = ScriptedPlanner({
            "추가": plan_of(("todo.add", {"text": "과제"})),
            "추가2": plan_of(("todo.add", {"text": "운동"})),
            "목록": plan_of(("todo.list", {})),
            "1번 완료": plan_of(("todo.done", {"id": "1"})),
            "완료한 거 지워": plan_of(("todo.delete", {"id": "done"})),
        })
        self.a = Assistant(Conversation(EchoBackend(), "s"), planner, self.engine,
                           write=lambda *x, **k: self.out.append("".join(map(str, x))))

    def test_flow(self):
        for t in ["추가", "추가2", "1번 완료", "목록"]:
            self.a.handle(t)
            self.assertIsNone(self.a.pending, t)  # 추가·완료·보기는 바로 실행
        self.assertIn("✔ 1. 과제", self.out[-1])
        self.a.handle("완료한 거 지워")
        self.assertIsNotNone(self.a.pending)     # 삭제는 승인
        self.assertIn("1. 과제 (완료)", self.out[-1])
        self.a.handle("응")
        self.assertIn("1개를 지웠어요", self.out[-1])
        self.assertNotIn("과제", self.engine.todos.list())
        self.assertIn("운동", self.engine.todos.list())

    def test_delete_targets_changed_after_approval_request(self):
        self.a.handle("추가")
        self.a.handle("1번 완료")
        self.a.handle("완료한 거 지워")
        self.engine.todos.add("새 일")
        self.engine.todos.mark_done("2")  # 승인 대기 중 완료 항목이 늘어남
        self.a.handle("응")
        self.assertIn("대상", self.out[-1])
        self.assertIn("새 일", self.engine.todos.list())  # 아무것도 안 지워짐
        self.assertIn("과제", self.engine.todos.list())

    def test_risk_levels(self):
        self.assertEqual(plan_of(("todo.add", {"text": "x"})).max_risk, Risk.LIGHT)
        self.assertEqual(plan_of(("todo.list", {})).max_risk, Risk.READ)
        self.assertTrue(needs_approval(plan_of(("todo.delete", {"id": "1"}))))


if __name__ == "__main__":
    unittest.main()
