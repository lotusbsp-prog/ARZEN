"""루틴 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from arzen.actions import ActionEngine, OpsError
from arzen.actions.routines import RoutineStore
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Plan, Planner
from arzen.core.planner import PLANNER_PROMPT
from arzen.llm import LLMBackend
from arzen.security import needs_approval
from tests.test_actions import EchoBackend, FakeOps, plan_of
from tests.test_timers_volume import VolumeOps

GAME = plan_of(("app.launch", {"name": "디코"}), ("app.launch", {"name": "롤"}),
               ("system.volume", {"action": "up", "amount": "30"}))
QUIET = plan_of(("system.volume", {"action": "mute"}), ("timer.set", {"duration": "25분", "message": "휴식"}))


class Planner2:
    """요청 문장별로 정해진 계획을 돌려주는 가짜 분류기 (루틴 저장 시 내용 변환에도 쓰임)."""

    def __init__(self, plans):
        self.plans = plans

    def plan(self, text, history=None):
        return self.plans.get(text, Plan("chat"))


class StoreTest(unittest.TestCase):
    def test_save_get_persist_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data" / "routines.json"
            store = RoutineStore(path)
            msg = store.save("게임 모드", GAME.actions)
            self.assertIn("'게임 모드' 루틴을 저장했어요", msg)
            self.assertIn("2. 프로그램 실행 (name=롤)", msg)
            again = RoutineStore(path)
            self.assertEqual(again.names(), ["게임 모드"])
            self.assertEqual([a.tool for a in again.get("게임모드 루틴")], ["app.launch", "app.launch", "system.volume"])
            self.assertIn("수정", again.save("게임 모드", QUIET.actions))  # 같은 이름은 수정
            again.delete("게임 모드")
            self.assertEqual(RoutineStore(path).names(), [])

    def test_forbidden_and_limits(self):
        store = RoutineStore()
        with self.assertRaises(OpsError):
            store.save("중첩", plan_of(("routine.run", {"name": "x"})).actions)
        with self.assertRaises(OpsError):
            store.save("스킬", plan_of(("skill.create", {"name": "abc", "goal": "x"})).actions)
        with self.assertRaises(OpsError):
            store.save("빈 것", [])
        with self.assertRaises(OpsError):
            store.get("없는 루틴")

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routines.json"
            path.write_text("{깨짐", encoding="utf-8")
            store = RoutineStore(path)
            self.assertIn("읽지 못해서", store.load_warning)
            self.assertEqual(store.names(), [])


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.out = []
        self.ops = VolumeOps()
        self.engine = ActionEngine(self.ops)
        planner = Planner2({
            "게임 모드 만들어줘": plan_of(("routine.save", {"name": "게임 모드", "request": "디코 롤 켜고 볼륨"})),
            "디코 롤 켜고 볼륨": GAME,
            "집중 모드 만들어": plan_of(("routine.save", {"name": "집중 모드", "request": "음소거 25분 타이머"})),
            "음소거 25분 타이머": QUIET,
            "게임 모드 켜줘": plan_of(("routine.run", {"name": "게임 모드"})),
            "집중 모드 켜줘": plan_of(("routine.run", {"name": "집중 모드"})),
            "게임 모드 지워": plan_of(("routine.delete", {"name": "게임 모드"})),
            "이상한 루틴": plan_of(("routine.save", {"name": "이상", "request": "뭔 소리야"})),
        })
        self.a = Assistant(Conversation(EchoBackend(), "s"), planner, self.engine,
                           write=lambda *x, **k: self.out.append("".join(map(str, x))))

    def test_save_does_not_execute(self):
        self.a.handle("게임 모드 만들어줘")
        self.assertIn("루틴을 저장했어요", self.out[-1])
        self.assertEqual(self.ops.started, [])
        self.assertEqual(self.ops.keys, [])
        self.assertIsNone(self.a.pending)

    def test_run_needs_approval_when_steps_do(self):
        self.a.handle("게임 모드 만들어줘")
        self.a.handle("게임 모드 켜줘")
        self.assertIsNotNone(self.a.pending)  # 프로그램 실행 단계가 있어 승인 필요
        self.assertIn("1. 프로그램 실행 (name=디코)", self.out[-1])
        self.a.handle("응")
        self.assertEqual([t for t, _ in self.ops.started], [r"%LOCALAPPDATA%\Discord\Update.exe",
                                                           r"C:\Riot Games\Riot Client\RiotClientServices.exe"])
        self.assertEqual(self.ops.keys, [("up", 15)])

    def test_light_routine_runs_immediately(self):
        self.a.handle("집중 모드 만들어")
        self.a.handle("집중 모드 켜줘")
        self.assertIsNone(self.a.pending)
        self.assertEqual(self.ops.keys, [("mute", 1)])
        self.assertIn("1번 타이머", self.out[-1])
        self.engine.timers.cancel(None)

    def test_delete_needs_approval(self):
        self.a.handle("게임 모드 만들어줘")
        self.a.handle("게임 모드 지워")
        self.assertIsNotNone(self.a.pending)
        self.assertIn("게임 모드: 프로그램 실행", self.out[-1])
        self.a.handle("응")
        self.assertEqual(self.engine.routines.names(), [])

    def test_unclear_request_not_saved(self):
        self.a.handle("이상한 루틴")
        self.assertIn("이해하지 못했어요", self.out[-1])
        self.assertEqual(self.engine.routines.names(), [])

    def test_unknown_routine(self):
        self.a.handle("게임 모드 켜줘")
        self.assertIn("루틴이 없어요", self.out[-1])
        self.assertIsNone(self.a.pending)


class PromptTest(unittest.TestCase):
    def test_routines_in_prompt_only_when_enabled(self):
        self.assertNotIn("routine.run", PLANNER_PROMPT)

        class JB(LLMBackend):
            def stream_chat(self, m):
                yield ""

            def chat_json(self, m, s):
                self.sys = m[0].content
                return {"type": "action", "actions": [{"tool": "routine.run", "args": {"name": "게임 모드"}}]}

        store = RoutineStore()
        store.save("게임 모드", GAME.actions)
        b = JB()
        self.assertEqual(Planner(b, routines=store).plan("게임 모드 켜").kind, "action")
        self.assertIn("저장된 루틴 (routine.run 으로 실행): 게임 모드", b.sys)
        self.assertEqual(Planner(b).plan("게임 모드 켜").kind, "chat")


if __name__ == "__main__":
    unittest.main()
