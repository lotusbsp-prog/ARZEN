"""타이머·알람, 볼륨, '간단' 등급 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import time
import unittest
from datetime import datetime, timedelta

from arzen.actions import ActionEngine, OpsError
from arzen.actions.timers import TimerManager, parse_clock, parse_duration
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Risk
from arzen.memory.store import KST
from arzen.security import needs_approval
from tests.test_actions import EchoBackend, FakeOps, ScriptedPlanner, plan_of

NOW = datetime(2026, 12, 3, 22, 40, tzinfo=KST)  # 목요일 오후 10시 40분


class ParseTest(unittest.TestCase):
    def test_duration(self):
        cases = {"10분": 600, "1시간 30분": 5400, "30초": 30, "90": 5400, "2h": 7200,
                 "1시간반": 5400, "5분 뒤": 300, "3분후": 180}
        for text, secs in cases.items():
            self.assertEqual(parse_duration(text), timedelta(seconds=secs), text)
        for bad in ["조금", "10분 정도", "", "분"]:
            with self.assertRaises(OpsError, msg=bad):
                parse_duration(bad)

    def test_clock(self):
        self.assertEqual(parse_clock("07:30", NOW), datetime(2026, 12, 4, 7, 30, tzinfo=KST))
        self.assertEqual(parse_clock("23:00", NOW), datetime(2026, 12, 3, 23, 0, tzinfo=KST))
        # 오전/오후 없이 "11시" → 오늘 밤 11시가 더 가까움
        self.assertEqual(parse_clock("11시", NOW), datetime(2026, 12, 3, 23, 0, tzinfo=KST))
        # "7시 반" → 19:30은 지났으니 내일 07:30
        self.assertEqual(parse_clock("7시 반", NOW), datetime(2026, 12, 4, 7, 30, tzinfo=KST))
        self.assertEqual(parse_clock("오후 3시 10분", NOW), datetime(2026, 12, 4, 15, 10, tzinfo=KST))
        self.assertEqual(parse_clock("오전 12시", NOW), datetime(2026, 12, 4, 0, 0, tzinfo=KST))
        for bad in ["25:00", "곧", "7시 70분"]:
            with self.assertRaises(OpsError, msg=bad):
                parse_clock(bad, NOW)


class FakeTimer:
    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.cancelled = seconds, fn, False

    def cancel(self):
        self.cancelled = True


class TimerManagerTest(unittest.TestCase):
    def setUp(self):
        self.alerts, self.created = [], []

        def start(seconds, fn):
            t = FakeTimer(seconds, fn)
            self.created.append(t)
            return t
        self.tm = TimerManager(self.alerts.append, clock=lambda: NOW, start_timer=start)

    def test_add_fire_list_cancel(self):
        msg = self.tm.add("10분", None, "라면")
        self.assertIn("1번 타이머: 오늘 오후 10시 50분", msg)
        self.assertEqual(self.created[0].seconds, 600)
        self.tm.add(None, "07:30", "기상")
        listing = self.tm.list()
        self.assertIn("타이머 2개", listing)
        self.assertIn("내일 오전 7시 30분", listing)
        self.created[0].fn()  # 1번 울림
        self.assertEqual(self.alerts, ["⏰ 라면"])
        self.assertNotIn("라면", self.tm.list())
        self.assertIn("1개를 취소", self.tm.cancel(None))
        self.assertTrue(self.created[1].cancelled)
        self.assertEqual(self.tm.list(), "설정된 타이머가 없어요.")

    def test_cancel_by_id(self):
        self.tm.add("1분", None, "a")
        self.tm.add("2분", None, "b")
        self.tm.cancel("2번")
        self.assertIn("a", self.tm.list())
        self.assertNotIn(" b", self.tm.list())
        with self.assertRaises(OpsError):
            self.tm.cancel("9")

    def test_limits(self):
        with self.assertRaises(OpsError):
            self.tm.add("25시간", None, "x")
        with self.assertRaises(OpsError):
            self.tm.add(None, None, "x")
        with self.assertRaises(OpsError):
            self.tm.add("1분", "07:00", "x")

    def test_real_thread_timer_fires(self):
        alerts = []
        tm = TimerManager(alerts.append)
        tm.add("1초", None, "진짜 타이머")
        time.sleep(1.5)
        self.assertEqual(alerts, ["⏰ 진짜 타이머"])


class VolumeOps(FakeOps):
    def __init__(self):
        super().__init__()
        self.keys, self.beeps = [], 0

    def volume_key(self, action, presses):
        self.keys.append((action, presses))

    def beep(self):
        self.beeps += 1


class EngineTest(unittest.TestCase):
    def test_volume(self):
        ops = VolumeOps()
        engine = ActionEngine(ops)
        engine.run(plan_of(("system.volume", {"action": "up"})), None)
        engine.run(plan_of(("system.volume", {"action": "down", "amount": "30%"})), None)
        engine.run(plan_of(("system.volume", {"action": "mute"})), None)
        self.assertEqual(ops.keys, [("up", 5), ("down", 15), ("mute", 1)])
        report = engine.run(plan_of(("system.volume", {"action": "sideways"})), None)
        self.assertFalse(report.ok)

    def test_light_risk_runs_without_approval(self):
        for plan in [plan_of(("system.volume", {"action": "up"})),
                     plan_of(("timer.set", {"duration": "5분"})),
                     plan_of(("timer.cancel", {}))]:
            self.assertEqual(plan.max_risk, Risk.LIGHT)
            self.assertFalse(needs_approval(plan))
        mixed = plan_of(("timer.set", {"duration": "5분"}), ("app.launch", {"name": "크롬"}))
        self.assertTrue(needs_approval(mixed))  # 섞이면 더 높은 등급을 따름

    def test_alert_reaches_callback_with_beep(self):
        ops, alerts = VolumeOps(), []
        engine = ActionEngine(ops, on_alert=alerts.append)
        engine._alert("⏰ 테스트")
        self.assertEqual(alerts, ["⏰ 테스트"])
        self.assertEqual(ops.beeps, 1)

    def test_assistant_flow(self):
        out = []
        ops = VolumeOps()
        a = Assistant(Conversation(EchoBackend(), "s"),
                      ScriptedPlanner({"10분 뒤 알려줘": plan_of(("timer.set", {"duration": "10분", "message": "라면"}))}),
                      ActionEngine(ops), write=lambda *x, **k: out.append("".join(map(str, x))))
        a.handle("10분 뒤 알려줘")
        self.assertIsNone(a.pending)
        self.assertIn("1번 타이머", out[-1])
        a.engine.timers.cancel(None)


if __name__ == "__main__":
    unittest.main()
