"""스킬(스스로 만드는 기능) 테스트 — 실제로 코드를 저장하고 별도 프로세스에서 실행한다.
실행: python -m unittest discover tests
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from arzen.actions import ActionEngine, OpsError
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import ACTION, Planner, validate
from arzen.core.planner import PLANNER_PROMPT
from arzen.llm import LLMBackend
from arzen.security import SecurityError, fingerprint, needs_approval
from arzen.skills import SkillManager, inspect_code
from tests.test_actions import EchoBackend, FakeOps, ScriptedPlanner, plan_of

DATE_FOLDER = '''```python
import os
from datetime import date

DESCRIPTION = "바탕화면에 오늘 날짜 이름의 폴더를 만든다"

def run(args: dict) -> str:
    path = os.path.join(args["folders"]["desktop"], "2026-12-03")
    if os.path.exists(path):
        return "이미 있어요."
    os.mkdir(path)
    print("이 출력은 결과에 섞이면 안 됨")
    return f"{os.path.basename(path)} 폴더를 만들었어요."
```'''


class CodeBackend(LLMBackend):
    def __init__(self, reply=DATE_FOLDER):
        self.reply, self.calls = reply, 0

    def stream_chat(self, messages):
        self.calls += 1
        yield self.reply if "파이썬 3.12 코드를 작성" in messages[0].content else "대화 답변"


class SkillTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.desktop = root / "Desktop"
        self.desktop.mkdir()
        self.backend = CodeBackend()
        self.skills = SkillManager(root / "skills", self.backend, folders={"desktop": self.desktop},
                                   python=sys.executable)

    def tearDown(self):
        self.tmp.cleanup()


class InspectTest(unittest.TestCase):
    def test_warnings_and_errors(self):
        desc, warnings = inspect_code('DESCRIPTION = "x"\nimport shutil, subprocess\n'
                                      'def run(args):\n    shutil.rmtree("a")\n    return "ok"\n')
        self.assertEqual(desc, "x")
        joined = " ".join(warnings)
        self.assertIn("rmtree", joined)
        self.assertIn("subprocess", joined)
        _, w = inspect_code('import os\ndef run(args):\n    return os.path.expanduser("~\\\\Desktop")\n')
        self.assertTrue(any("expanduser" in x for x in w))
        self.assertTrue(any("경로 직접 지정" in x for x in w))
        _, w = inspect_code('def run(args):\n    return open(r"C:\\Users\\a.txt").read()\n')
        self.assertTrue(any("경로 직접 지정" in x for x in w))
        _, w = inspect_code('def run(args):\n    return args["folders"]["desktop"]\n')
        self.assertEqual(w, [])
        with self.assertRaises(OpsError):
            inspect_code("def run(args):\n  return (")   # 문법 오류
        with self.assertRaises(OpsError):
            inspect_code("def main():\n  return 1\n")     # run 없음


class ManagerTest(SkillTestBase):
    def test_create_approve_run(self):
        info = self.skills.create("make_date_folder", "바탕화면에 날짜 폴더")
        self.assertFalse(info.approved)
        self.assertEqual(info.description, "바탕화면에 오늘 날짜 이름의 폴더를 만든다")
        self.assertTrue(info.path.read_text(encoding="utf-8").startswith("# 아르젠이 자동으로 만든 기능"))
        self.skills.approve(info.name, info.sha)
        self.assertTrue(self.skills.info(info.name).approved)
        result = self.skills.run(info.name)
        self.assertEqual(result, "2026-12-03 폴더를 만들었어요.")   # print 출력은 섞이지 않음
        self.assertTrue((self.desktop / "2026-12-03").is_dir())

    def test_code_change_revokes_approval(self):
        info = self.skills.create("make_date_folder", "x")
        self.skills.approve(info.name, info.sha)
        info.path.write_text(info.code + "\n# 한 줄 추가\n", encoding="utf-8")
        self.assertFalse(self.skills.info(info.name).approved)

    def test_bad_name_and_duplicate(self):
        for bad in ["MakeFolder", "../evil", "a", "폴더"]:
            with self.assertRaises(OpsError, msg=bad):
                self.skills.create(bad, "x")
        self.skills.create("make_date_folder", "x")
        with self.assertRaises(OpsError):
            self.skills.create("make_date_folder", "x")

    def test_invalid_generated_code_not_saved(self):
        self.backend.reply = "```python\ndef nope(:\n```"
        with self.assertRaises(OpsError):
            self.skills.create("broken_skill", "x")
        self.assertFalse((self.skills.folder / "broken_skill.py").exists())

    def test_runtime_error_and_timeout(self):
        self.skills.folder.mkdir()
        (self.skills.folder / "crash.py").write_text(
            'DESCRIPTION="x"\ndef run(args):\n    raise ValueError("터짐")\n', encoding="utf-8")
        with self.assertRaises(OpsError) as ctx:
            self.skills.run("crash")
        self.assertIn("ValueError: 터짐", str(ctx.exception))
        (self.skills.folder / "slow.py").write_text(
            'import time\nDESCRIPTION="x"\ndef run(args):\n    time.sleep(10)\n', encoding="utf-8")
        with self.assertRaises(OpsError) as ctx:
            self.skills.run("slow", timeout=1)
        self.assertIn("끝나지 않아서", str(ctx.exception))

    def test_list(self):
        self.assertEqual(self.skills.describe_all(), "아직 만든 기능이 없어요.")
        self.skills.create("make_date_folder", "x")
        self.assertIn("make_date_folder: 바탕화면에 오늘 날짜", self.skills.describe_all())
        self.assertIn("(승인 전)", self.skills.describe_all())


class FlowTest(SkillTestBase):
    def make(self):
        out = []
        engine = ActionEngine(FakeOps(), skills=self.skills)
        planner = ScriptedPlanner({
            "날짜 폴더 만들어줘": plan_of(("skill.create", {"name": "make_date_folder", "goal": "날짜 폴더"})),
            "또 만들어줘": plan_of(("skill.run", {"name": "make_date_folder"})),
        })
        a = Assistant(Conversation(self.backend, "s"), planner, engine,
                      write=lambda *x, **k: out.append("".join(map(str, x))))
        return a, out

    def test_create_then_reuse_without_approval(self):
        a, out = self.make()
        a.handle("날짜 폴더 만들어줘")
        self.assertIsNotNone(a.pending)                 # 첫 실행은 승인 필요
        text = out[-1]
        self.assertIn("승인이 필요해요", text)
        self.assertIn("skills/make_date_folder.py", text)
        self.assertFalse((self.desktop / "2026-12-03").exists())
        a.handle("응")
        self.assertIn("폴더를 만들었어요", out[-1])
        (self.desktop / "2026-12-03").rmdir()
        a.handle("또 만들어줘")                           # 승인된 코드 → 바로 실행
        self.assertIsNone(a.pending)
        self.assertIn("폴더를 만들었어요", out[-1])

    def test_code_swapped_while_waiting(self):
        a, out = self.make()
        a.handle("날짜 폴더 만들어줘")
        path = self.skills.folder / "make_date_folder.py"
        path.write_text(path.read_text(encoding="utf-8").replace("os.mkdir(path)", "pass"), encoding="utf-8")
        a.handle("응")
        self.assertIn("대상이 바뀌어서", out[-1])            # 승인한 코드와 달라서 실행 안 함
        self.assertFalse(self.skills.info("make_date_folder").approved)

    def test_unapproved_skill_cannot_bypass(self):
        engine = ActionEngine(FakeOps(), skills=self.skills)
        self.skills.create("make_date_folder", "x")
        plan = plan_of(("skill.run", {"name": "make_date_folder"}))
        engine.prepare(plan)
        self.assertTrue(needs_approval(plan))
        with self.assertRaises(SecurityError):
            engine.run(plan, None)
        self.assertFalse((self.desktop / "2026-12-03").exists())


class PlannerSwitchTest(unittest.TestCase):
    def test_prompt_and_switch(self):
        self.assertNotIn("skill.create", PLANNER_PROMPT)  # 스킬 꺼짐: 지시문에 없음

        class Skills:
            def prompt_lines(self):
                return ["- make_date_folder: 날짜 폴더"]

        class JB(LLMBackend):
            def stream_chat(self, m):
                yield ""

            def chat_json(self, m, s):
                self.sys = m[0].content
                return {"type": "action", "actions": [{"tool": "skill.run", "args": {"name": "make_date_folder"}}]}

        b = JB()
        self.assertEqual(Planner(b, skills=Skills()).plan("날짜 폴더").kind, ACTION)
        self.assertIn("make_date_folder: 날짜 폴더", b.sys)
        self.assertEqual(Planner(b, skills=None).plan("날짜 폴더").kind, "chat")  # 꺼지면 거부

    def test_engine_without_skills(self):
        report = ActionEngine(FakeOps()).run(plan_of(("skill.list", {})), None)
        self.assertFalse(report.ok)
        self.assertIn("꺼져", report.describe())


if __name__ == "__main__":
    unittest.main()


class InputPassTest(SkillTestBase):
    def test_create_passes_input_to_first_run(self):
        self.backend.reply = '''```python
import os
DESCRIPTION = "바탕화면에 텍스트 파일을 만든다"
def run(args):
    name, text = args["input"].split("|", 1)
    path = os.path.join(args["folders"]["desktop"], name)
    if os.path.exists(path):
        return "이미 있어요."
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return f"{name} 파일을 만들었어요."
```'''
        engine = ActionEngine(FakeOps(), skills=self.skills)
        plan = plan_of(("skill.create", {"name": "write_text_file", "goal": "x", "input": "메모.txt|안녕"}))
        engine.prepare(plan)
        self.assertEqual(plan.actions[0].args, {"name": "write_text_file", "input": "메모.txt|안녕"})
        report = engine.run(plan, fingerprint(plan))
        self.assertTrue(report.ok, report.describe())
        self.assertEqual((self.desktop / "메모.txt").read_text(encoding="utf-8"), "안녕")


class SequenceBackend(LLMBackend):
    """코드 생성 요청마다 준비한 답을 차례로 돌려준다."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def stream_chat(self, messages):
        self.requests.append(messages)
        yield self.replies.pop(0)


GOOD_MB = '''```python
DESCRIPTION = "크기를 MB로 알려 준다"
def run(args):
    return "184.8MB예요."
```'''
CRASHY = '''```python
DESCRIPTION = "가장 큰 파일"
def run(args):
    raise KeyError("downloads")
```'''


class RetryFixDeleteTest(SkillTestBase):
    def manager(self, replies):
        self.backend = SequenceBackend(replies)
        self.skills.backend = self.backend
        return self.skills

    def test_retry_after_format_error(self):
        m = self.manager(["```python\ndef nope(:\n```", GOOD_MB])
        info = m.create("find_largest_file", "가장 큰 파일")
        self.assertEqual(info.description, "크기를 MB로 알려 준다")
        retry_msg = self.backend.requests[1][-1].content
        self.assertIn("문법 오류", retry_msg)          # 두 번째 요청에 오류 내용 전달

    def test_gives_up_after_attempts(self):
        m = self.manager(["엉뚱한 답", "def main(): pass"])
        with self.assertRaises(OpsError) as ctx:
            m.create("find_largest_file", "x")
        self.assertIn("2번 시도", str(ctx.exception))
        self.assertFalse((m.folder / "find_largest_file.py").exists())

    def test_fix_uses_last_error_and_needs_reapproval(self):
        m = self.manager([CRASHY, GOOD_MB])
        info = m.create("find_largest_file", "x")
        m.approve(info.name, info.sha)
        with self.assertRaises(OpsError) as ctx:
            m.run("find_largest_file")
        self.assertIn("고쳐줘", str(ctx.exception))
        fixed = m.fix("find_largest_file", "MB로")
        request = self.backend.requests[-1][-1].content
        self.assertIn("KeyError", request)            # 최근 실행 오류 전달
        self.assertIn("raise KeyError", request)      # 기존 코드 전달
        self.assertFalse(fixed.approved)              # 바뀐 코드는 다시 승인 필요
        self.assertEqual(len(list((m.folder / "_trash").glob("find_largest_file.*.py"))), 1)  # 이전 코드 보관
        m.approve(fixed.name, fixed.sha)
        self.assertEqual(m.run("find_largest_file"), "184.8MB예요.")

    def test_delete_moves_to_trash(self):
        m = self.manager([GOOD_MB])
        info = m.create("find_largest_file", "x")
        m.approve(info.name, info.sha)
        msg = m.delete("find_largest_file")
        self.assertIn("_trash", msg)
        self.assertFalse(info.path.exists())
        self.assertEqual(m.list(), [])
        self.assertNotIn("find_largest_file", m._registry())

    def test_flow_fix_and_delete_through_assistant(self):
        m = self.manager([CRASHY, GOOD_MB])
        engine = ActionEngine(FakeOps(), skills=m)
        out = []
        planner = ScriptedPlanner({
            "만들어": plan_of(("skill.create", {"name": "find_largest_file", "goal": "x"})),
            "고쳐줘": plan_of(("skill.fix", {"name": "find_largest_file", "problem": "MB"})),
            "지워": plan_of(("skill.delete", {"name": "find_largest_file"})),
        })
        a = Assistant(Conversation(EchoBackend(), "s"), planner, engine,
                      write=lambda *x, **k: out.append("".join(map(str, x))))
        a.handle("만들어")
        a.handle("응")
        self.assertIn("KeyError", out[-1])
        a.handle("고쳐줘")
        self.assertIsNotNone(a.pending)               # 고친 코드 → 승인 필요
        a.handle("응")
        self.assertIn("184.8MB예요", out[-1])
        a.handle("지워")
        self.assertIsNotNone(a.pending)               # 지우기 → 승인 필요
        a.handle("응")
        self.assertIn("지웠어요", out[-1])
        self.assertEqual(m.list(), [])


class ExistingCreateTest(SkillTestBase):
    def test_create_of_existing_skill_reuses_it(self):
        engine = ActionEngine(FakeOps(), skills=self.skills)
        info = self.skills.create("make_date_folder", "x")
        self.skills.approve(info.name, info.sha)
        calls = self.backend.calls
        plan = plan_of(("skill.create", {"name": "make_date_folder", "goal": "또 만들기"}))
        engine.prepare(plan)
        self.assertEqual(self.backend.calls, calls)          # 코드를 새로 만들지 않음
        self.assertEqual(plan.actions[0].tool, "skill.run")
        self.assertFalse(needs_approval(plan))               # 이미 승인된 기능이라 바로 실행
        report = engine.run(plan, None)
        self.assertTrue(report.ok, report.describe())
