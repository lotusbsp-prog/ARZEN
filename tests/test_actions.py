"""SECURITY + ACTION ENGINE + 턴 처리 흐름 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from arzen.actions import ActionEngine, OpsError, SystemOps
from arzen.actions.apps import find_app
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Plan, validate
from arzen.llm import LLMBackend
from arzen.security import (
    PendingApproval, Reply, SecurityError, authorize, fingerprint, needs_approval, parse_reply,
)
from arzen.security import policy


def plan_of(*actions) -> Plan:
    return validate({"type": "action", "actions": [
        {"tool": t, "args": a} for t, a in actions]})


class FakeOps(SystemOps):
    def __init__(self, running=(), shortcuts=(), fail_targets=()):
        self.started, self.urls, self.killed = [], [], []
        self.running = list(running)
        self._shortcuts = [Path(s) for s in shortcuts]
        self.fail_targets = set(fail_targets)

    def start(self, target, args=()):
        if target in self.fail_targets:
            raise OpsError(f"실패: {target}")
        self.started.append((target, tuple(args)))

    def open_url(self, url):
        self.urls.append(url)

    def kill(self, image_name):
        if image_name in self.running:
            self.running.remove(image_name)
            self.killed.append(image_name)
            return True
        return False

    def list_processes(self):
        return list(self.running)

    def shortcuts(self):
        return list(self._shortcuts)


# ---------------- SECURITY ----------------
class ReplyTest(unittest.TestCase):
    def test_approve(self):
        for t in ["ㅇㅇ", "응", "네", "해줘", "ㄱㄱ", "실행해요", "OK", "응 해줘", "넵!"]:
            self.assertIs(parse_reply(t), Reply.APPROVE, t)

    def test_deny(self):
        for t in ["ㄴㄴ", "아니", "아니요", "취소", "하지 마", "no"]:
            self.assertIs(parse_reply(t), Reply.DENY, t)

    def test_other(self):
        for t in ["꺼줘", "크롬 말고 엣지 켜", "음 잠깐", "디스코드도 켜줘"]:
            self.assertIs(parse_reply(t), Reply.OTHER, t)


class AuthorizeTest(unittest.TestCase):
    def test_read_needs_no_approval(self):
        plan = plan_of(("system.time", {}))
        self.assertFalse(needs_approval(plan))
        authorize(plan, None)

    def test_change_requires_matching_fingerprint(self):
        plan = plan_of(("app.launch", {"name": "크롬"}))
        with self.assertRaises(SecurityError):
            authorize(plan, None)
        authorize(plan, fingerprint(plan))
        other = plan_of(("app.launch", {"name": "엣지"}))
        with self.assertRaises(SecurityError):
            authorize(other, fingerprint(plan))

    def test_pending_expiry(self):
        p = PendingApproval(plan_of(("app.launch", {"name": "크롬"})))
        self.assertFalse(p.expired())
        self.assertTrue(p.expired(time.monotonic() + policy.APPROVAL_TIMEOUT_SEC + 1))


# ---------------- ACTION ENGINE ----------------
class EngineTest(unittest.TestCase):
    def run_plan(self, engine, plan):
        return engine.run(plan, fingerprint(plan))

    def test_alias_launch(self):
        self.assertEqual(find_app("디코").id, "discord")
        self.assertEqual(find_app("리그오브 레전드").id, "league")
        ops = FakeOps()
        report = self.run_plan(ActionEngine(ops), plan_of(("app.launch", {"name": "크롬"})))
        self.assertTrue(report.ok)
        self.assertEqual(ops.started, [("shell:chrome", ())])

    def test_launch_falls_back_to_shortcut(self):
        ops = FakeOps(fail_targets={"shell:chrome"},
                      shortcuts=[r"C:\SM\Google Chrome.lnk", r"C:\SM\Uninstall Chrome.lnk"])
        engine = ActionEngine(ops)
        report = self.run_plan(engine, plan_of(("app.launch", {"name": "크롬"})))
        self.assertTrue(report.ok)
        self.assertEqual(ops.started[-1][0], str(Path(r"C:\SM\Google Chrome.lnk")))
        self.assertEqual(engine.launched, ["크롬"])

    def test_unknown_app_via_shortcut(self):
        ops = FakeOps(shortcuts=[r"C:\SM\카카오맵.lnk"])
        report = self.run_plan(ActionEngine(ops), plan_of(("app.launch", {"name": "카카오맵"})))
        self.assertTrue(report.ok)

    def test_launch_not_found(self):
        report = self.run_plan(ActionEngine(FakeOps()), plan_of(("app.launch", {"name": "없는프로그램"})))
        self.assertFalse(report.ok)
        self.assertIn("찾지 못했어요", report.describe())

    def test_terminate(self):
        ops = FakeOps(running=["Discord.exe"])
        report = self.run_plan(ActionEngine(ops), plan_of(("app.terminate", {"name": "디코"})))
        self.assertTrue(report.ok)
        self.assertEqual(ops.killed, ["Discord.exe"])
        report = self.run_plan(ActionEngine(ops), plan_of(("app.terminate", {"name": "디코"})))
        self.assertIn("실행 중이 아니에요", report.describe())

    def test_terminate_protected(self):
        ops = FakeOps(running=["explorer.exe", "svchost.exe"])
        for name in ["탐색기", "svchost", "explorer.exe"]:
            report = self.run_plan(ActionEngine(ops), plan_of(("app.terminate", {"name": name})))
            self.assertFalse(report.ok, name)
        self.assertEqual(ops.killed, [])

    def test_terminate_unknown_korean_name_refused(self):
        report = self.run_plan(ActionEngine(FakeOps()), plan_of(("app.terminate", {"name": "이상한 앱"})))
        self.assertFalse(report.ok)

    def test_web_and_time_and_list(self):
        ops = FakeOps(running=["chrome.exe", "chrome.exe", "Discord.exe", "svchost.exe"])
        engine = ActionEngine(ops)
        plan = plan_of(("web.open", {"url": "https://www.youtube.com"}),
                       ("system.time", {}), ("process.list", {}))
        report = self.run_plan(engine, plan)
        self.assertTrue(report.ok)
        self.assertEqual(ops.urls, ["https://www.youtube.com"])
        text = report.describe()
        self.assertIn("지금은", text)
        self.assertIn("크롬", text)
        self.assertIn("디스코드", text)

    def test_unapproved_change_blocked_before_any_action(self):
        ops = FakeOps()
        with self.assertRaises(SecurityError):
            ActionEngine(ops).run(plan_of(("app.launch", {"name": "크롬"})), None)
        self.assertEqual(ops.started, [])

    def test_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "data" / "actions.log"
            engine = ActionEngine(FakeOps(), log_path=log)
            engine.run(plan_of(("system.time", {})), None)
            entry = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(entry["tool"], "system.time")
            self.assertTrue(entry["ok"])


# ---------------- 턴 처리 흐름 ----------------
class ScriptedPlanner:
    def __init__(self, plans):
        self.plans = dict(plans)

    def plan(self, text, history=None):
        return self.plans.get(text, Plan("chat"))


class EchoBackend(LLMBackend):
    def stream_chat(self, messages):
        yield "대화 답변"


class AssistantFlowTest(unittest.TestCase):
    def setUp(self):
        self.out = []
        self.ops = FakeOps(running=["chrome.exe"])
        self.engine = ActionEngine(self.ops)
        planner = ScriptedPlanner({
            "크롬 켜줘": plan_of(("app.launch", {"name": "크롬"})),
            "몇 시야": plan_of(("system.time", {})),
            "엣지 켜줘": plan_of(("app.launch", {"name": "엣지"})),
        })
        self.conv = Conversation(EchoBackend(), "시스템")
        self.a = Assistant(self.conv, planner, self.engine,
                           write=lambda *args, **kw: self.out.append("".join(map(str, args))))

    def text(self):
        return "\n".join(self.out)

    def test_approve_flow(self):
        self.a.handle("크롬 켜줘")
        self.assertIn("실행할까요?", self.text())
        self.assertEqual(self.ops.started, [])  # 승인 전에는 실행 안 함
        self.a.handle("ㅇㅇ")
        self.assertEqual(self.ops.started, [("shell:chrome", ())])
        self.assertIn("[실행 결과]", self.conv.history[-1].content)

    def test_deny_flow(self):
        self.a.handle("크롬 켜줘")
        self.a.handle("ㄴㄴ")
        self.assertEqual(self.ops.started, [])
        self.assertIn("취소", self.text())

    def test_other_input_cancels_pending(self):
        self.a.handle("크롬 켜줘")
        self.a.handle("엣지 켜줘")  # 승인 대신 새 요청 → 이전 계획 취소, 새 승인 대기
        self.a.handle("응")
        self.assertEqual(self.ops.started, [("shell:msedge", ())])

    def test_read_runs_immediately(self):
        self.a.handle("몇 시야")
        self.assertIn("지금은", self.text())
        self.assertIsNone(self.a.pending)

    def test_expired_approval_not_executed(self):
        self.a.handle("크롬 켜줘")
        self.a.pending.created -= policy.APPROVAL_TIMEOUT_SEC + 1
        self.a.handle("응")
        self.assertEqual(self.ops.started, [])
        self.assertIn("시간이 지나서", self.text())

    def test_tampered_plan_not_executed(self):
        self.a.handle("크롬 켜줘")
        # 승인 대기 중 계획 내용이 바뀐 경우 (승인 지문과 불일치)
        self.a.pending.plan = plan_of(("app.launch", {"name": "엣지"}))
        self.a.handle("응")
        self.assertEqual(self.ops.started, [])
        self.assertIn("달라서 실행하지 않았어요", self.text())

    def test_chat(self):
        self.a.handle("안녕")
        self.assertIn("대화 답변", "".join(self.out))  # 답변은 단어 단위로 나뉘어 출력됨


if __name__ == "__main__":
    unittest.main()
