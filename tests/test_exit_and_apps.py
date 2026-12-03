"""아르젠 종료 명령과 사용자 앱 등록(apps.json) 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from arzen.actions import ActionEngine
from arzen.actions.apps import AppRegistry
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import ACTION, validate
from arzen.security import fingerprint
from tests.test_actions import EchoBackend, FakeOps, ScriptedPlanner, plan_of


class ExitTest(unittest.TestCase):
    def make(self, plans):
        out = []
        ops = FakeOps()
        a = Assistant(Conversation(EchoBackend(), "s"), ScriptedPlanner(plans), ActionEngine(ops),
                      write=lambda *x, **k: out.append("".join(map(str, x))))
        return a, out, ops

    def test_exit_tool(self):
        a, out, _ = self.make({"아르젠 꺼줘": plan_of(("arzen.exit", {}))})
        a.handle("아르젠 꺼줘")
        self.assertTrue(a.exit_requested)
        self.assertIn("종료할게요", out[-1])

    def test_terminate_self_is_converted(self):
        for name in ["아르젠", "ARZEN", "아 르 젠"]:
            plan = validate({"type": "action", "actions": [
                {"tool": "app.terminate", "args": {"name": name}}]})
            self.assertEqual(plan.kind, ACTION)
            self.assertEqual(plan.actions[0].tool, "arzen.exit", name)

    def test_other_terminate_unchanged(self):
        plan = validate({"type": "action", "actions": [{"tool": "app.terminate", "args": {"name": "크롬"}}]})
        self.assertEqual(plan.actions[0].tool, "app.terminate")

    def test_mixed_plan_does_not_exit(self):
        a, out, ops = self.make({"크롬 켜고 꺼져": plan_of(("app.launch", {"name": "크롬"}), ("arzen.exit", {}))})
        a.handle("크롬 켜고 꺼져")
        self.assertFalse(a.exit_requested)
        self.assertIsNotNone(a.pending)  # 크롬 실행은 승인 대기
        self.assertEqual(len(a.pending.plan.actions), 1)


class AppRegistryTest(unittest.TestCase):
    def write(self, data) -> Path:
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "apps.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def tearDown(self):
        if hasattr(self, "tmp"):
            self.tmp.cleanup()

    def test_missing_file_uses_builtin(self):
        reg, warnings = AppRegistry.from_file("/없는/경로/apps.json")
        self.assertEqual(warnings, [])
        self.assertEqual(reg.find("디코").id, "discord")

    def test_user_app_and_override(self):
        path = self.write({"apps": [
            {"title": "내 롤", "aliases": ["롤"], "path": r"D:\Riot\RiotClientServices.exe",
             "args": ["--launch-product=league_of_legends"], "processes": ["LeagueClient.exe"]},
            {"title": "노션", "aliases": ["notion"], "processes": ["Notion.exe"]},
        ]})
        reg, warnings = AppRegistry.from_file(path)
        self.assertEqual(warnings, [])
        lol = reg.find("롤")
        self.assertEqual(lol.title, "내 롤")                     # 기본 '롤'을 덮어씀
        self.assertEqual(lol.launch[0].args, ("--launch-product=league_of_legends",))
        self.assertEqual(reg.find("notion").shortcut_names, ("노션",))  # 경로 없으면 시작 메뉴 검색
        self.assertEqual(reg.find("크롬").id, "chrome")           # 나머지 기본 앱 유지
        titles = [a.title for a in reg.all()]
        self.assertIn("내 롤", titles)
        self.assertNotIn("리그 오브 레전드", titles)               # 완전히 덮인 기본 앱은 목록에서 빠짐

    def test_invalid_entries_skipped(self):
        path = self.write({"apps": [
            {"aliases": ["x"]},
            {"title": "나쁜앱", "processes": ["evil.exe & del *"]},
            {"title": "좋은앱", "aliases": "좋은"},
        ]})
        reg, warnings = AppRegistry.from_file(path)
        self.assertEqual(len(warnings), 2)
        self.assertIsNotNone(reg.find("좋은"))

    def test_broken_json(self):
        reg, warnings = AppRegistry.from_file(self.write("{ 깨진"))
        self.assertTrue(warnings)
        self.assertIsNotNone(reg.find("크롬"))

    def test_engine_uses_user_app(self):
        path = self.write({"apps": [{"title": "내 롤", "aliases": ["롤"], "path": r"D:\Riot\R.exe",
                                     "args": ["--x"], "processes": ["LeagueClient.exe"]}]})
        reg, _ = AppRegistry.from_file(path)
        ops = FakeOps(running=["LeagueClient.exe"])
        engine = ActionEngine(ops, apps=reg)
        plan = plan_of(("app.launch", {"name": "롤"}))
        report = engine.run(plan, fingerprint(plan))
        self.assertEqual(ops.started, [(r"D:\Riot\R.exe", ("--x",))])
        self.assertIn("내 롤 실행했어요", report.describe())
        plan = plan_of(("app.terminate", {"name": "롤"}))
        engine.run(plan, fingerprint(plan))
        self.assertEqual(ops.killed, ["LeagueClient.exe"])

    def test_user_cannot_unprotect_system_process(self):
        path = self.write({"apps": [{"title": "탐색기2", "aliases": ["탐색기"], "processes": ["explorer.exe"]}]})
        reg, _ = AppRegistry.from_file(path)
        ops = FakeOps(running=["explorer.exe"])
        plan = plan_of(("app.terminate", {"name": "탐색기"}))
        report = ActionEngine(ops, apps=reg).run(plan, fingerprint(plan))
        self.assertFalse(report.ok)
        self.assertEqual(ops.killed, [])


if __name__ == "__main__":
    unittest.main()
