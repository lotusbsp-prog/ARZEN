"""FILE MANAGER 테스트 (임시 폴더에서 실제 파일로 확인). 실행: python -m unittest discover tests"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from arzen.actions import ActionEngine, OpsError
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core import Plan, validate
from arzen.security import SecurityError, fingerprint
from tests.test_actions import EchoBackend, FakeOps, ScriptedPlanner, plan_of


class FileOps(FakeOps):
    """임시 폴더를 사용자 폴더로 쓰고, 휴지통은 별도 폴더로 이동시키는 가짜 OS."""

    def __init__(self, root: Path):
        super().__init__()
        self.root = root
        self.trash_dir = root / "_trash"
        self.trash_dir.mkdir()
        self.folders = {k: root / v for k, v in {
            "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads",
            "pictures": "Pictures", "music": "Music", "videos": "Videos"}.items()}
        for p in self.folders.values():
            p.mkdir()
        self.trashed: list[str] = []

    def known_folders(self):
        return dict(self.folders)

    def trash(self, paths):
        for p in paths:
            shutil.move(str(p), str(self.trash_dir / p.name))
            self.trashed.append(p.name)


class FileTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ops = FileOps(Path(self.tmp.name))
        self.engine = ActionEngine(self.ops)
        self.dl = self.ops.folders["downloads"]
        for name in ["a.zip", "b.zip", "보고서.pdf", "사진.jpg", "과제1.hwp"]:
            (self.dl / name).write_text("x", encoding="utf-8")
        (self.dl / "과제").mkdir()
        (self.dl / "과제" / "c.zip").write_text("x")
        (self.ops.root / "secret.txt").write_text("outside")

    def tearDown(self):
        self.tmp.cleanup()

    def prepared(self, *actions) -> Plan:
        plan = plan_of(*actions)
        self.assertEqual(plan.kind, "action", plan.errors)
        self.engine.prepare(plan)
        return plan

    def run_approved(self, plan):
        return self.engine.run(plan, fingerprint(plan))


class FolderTest(FileTestBase):
    def test_aliases_and_subfolder(self):
        fm = self.engine.files
        self.assertEqual(fm.resolve_folder("다운로드"), Path(os.path.realpath(self.dl)))
        self.assertEqual(fm.resolve_folder("다운로드/과제").name, "과제")
        self.assertEqual(fm.resolve_folder("바탕 화면").name, "Desktop")

    def test_outside_blocked(self):
        fm = self.engine.files
        for bad in ["다운로드/..", "다운로드/../..", "C:/Windows", "시스템", "다운로드/../../secret.txt"]:
            with self.assertRaises(OpsError, msg=bad):
                fm.resolve_folder(bad)

    def test_symlink_escape_blocked(self):
        link = self.dl / "탈출"
        try:
            os.symlink(self.ops.root, link)
        except (OSError, NotImplementedError):
            self.skipTest("심볼릭 링크 생성 불가")
        with self.assertRaises(OpsError):
            self.engine.files.resolve_folder("다운로드/탈출")


class ReadTest(FileTestBase):
    def test_list(self):
        report = self.engine.run(plan_of(("file.list", {"folder": "다운로드"})), None)
        text = report.describe()
        self.assertTrue(report.ok, text)
        self.assertIn("[폴더] 과제", text)
        self.assertIn("보고서.pdf", text)

    def test_search(self):
        report = self.engine.run(plan_of(("file.search", {"query": "*.zip"})), None)
        text = report.describe()
        self.assertIn("다운로드/a.zip", text)
        self.assertIn("다운로드/과제/c.zip", text)
        self.assertNotIn("secret", text)


class DeleteTest(FileTestBase):
    def test_delete_pattern_top_level_only(self):
        plan = self.prepared(("file.delete", {"folder": "다운로드", "pattern": "*.zip"}))
        self.assertEqual(plan.resolved[0]["files"], ["다운로드/a.zip", "다운로드/b.zip"])
        self.assertIn("다운로드/a.zip", plan.describe())
        report = self.run_approved(plan)
        self.assertTrue(report.ok, report.describe())
        self.assertEqual(sorted(self.ops.trashed), ["a.zip", "b.zip"])
        self.assertTrue((self.dl / "과제" / "c.zip").exists())  # 하위 폴더는 건드리지 않음

    def test_delete_all_except(self):
        plan = self.prepared(("file.delete", {"folder": "다운로드", "pattern": "*", "exclude": "*.hwp"}))
        names = plan.resolved[0]["files"]
        self.assertNotIn("다운로드/과제1.hwp", names)
        self.assertEqual(len(names), 4)

    def test_no_match(self):
        with self.assertRaises(OpsError):
            self.prepared(("file.delete", {"folder": "다운로드", "pattern": "*.exe"}))

    def test_changed_targets_not_executed(self):
        plan = self.prepared(("file.delete", {"folder": "다운로드", "pattern": "*.zip"}))
        fp = fingerprint(plan)
        (self.dl / "새로운.zip").write_text("x")  # 승인 후 대상이 늘어남
        report = self.engine.run(plan, fp)
        self.assertFalse(report.ok)
        self.assertIn("대상이 바뀌어서", report.describe())
        self.assertEqual(self.ops.trashed, [])

    def test_unprepared_delete_refused(self):
        plan = plan_of(("file.delete", {"folder": "다운로드", "pattern": "*.zip"}))
        report = self.engine.run(plan, fingerprint(plan))
        self.assertFalse(report.ok)
        self.assertEqual(self.ops.trashed, [])

    def test_resolved_tampering_breaks_fingerprint(self):
        plan = self.prepared(("file.delete", {"folder": "다운로드", "pattern": "a.zip"}))
        fp = fingerprint(plan)
        plan.resolved[0]["paths"].append(str(self.dl / "보고서.pdf"))
        with self.assertRaises(SecurityError):
            self.engine.run(plan, fp)


class MoveOpenTest(FileTestBase):
    def test_move(self):
        plan = self.prepared(("file.move", {"folder": "다운로드", "pattern": "*.pdf", "dest": "문서"}))
        self.assertEqual(plan.resolved[0]["dest"], "문서")
        report = self.run_approved(plan)
        self.assertTrue(report.ok, report.describe())
        self.assertTrue((self.ops.folders["documents"] / "보고서.pdf").exists())
        self.assertFalse((self.dl / "보고서.pdf").exists())

    def test_move_same_folder_refused(self):
        with self.assertRaises(OpsError):
            self.prepared(("file.move", {"folder": "다운로드", "pattern": "*", "dest": "다운로드"}))

    def test_move_skips_existing(self):
        (self.ops.folders["documents"] / "보고서.pdf").write_text("old")
        plan = self.prepared(("file.move", {"folder": "다운로드", "pattern": "*.pdf", "dest": "문서"}))
        report = self.run_approved(plan)
        self.assertIn("건너뜀", report.describe())
        self.assertEqual((self.ops.folders["documents"] / "보고서.pdf").read_text(), "old")

    def test_open(self):
        plan = self.prepared(("file.open", {"folder": "다운로드", "name": "보고서"}))
        report = self.run_approved(plan)
        self.assertTrue(report.ok, report.describe())
        self.assertTrue(self.ops.started[-1][0].endswith("보고서.pdf"))

    def test_open_ambiguous(self):
        with self.assertRaises(OpsError):
            self.prepared(("file.open", {"folder": "다운로드", "name": "zip"}))


class AssistantFileFlowTest(FileTestBase):
    def test_delete_flow(self):
        out = []
        planner = ScriptedPlanner({
            "zip 지워": plan_of(("file.delete", {"folder": "다운로드", "pattern": "*.zip"})),
            "exe 지워": plan_of(("file.delete", {"folder": "다운로드", "pattern": "*.exe"})),
        })
        a = Assistant(Conversation(EchoBackend(), "시스템"), planner, self.engine,
                      write=lambda *x, **k: out.append("".join(map(str, x))))
        a.handle("exe 지워")
        self.assertIsNone(a.pending)  # 대상이 없으면 승인 요청 안 함
        self.assertIn("조건에 맞는 파일이 없어요", out[-1])
        a.handle("zip 지워")
        self.assertIn("다운로드/a.zip", out[-1])
        self.assertIn("휴지통", out[-1])
        self.assertEqual(self.ops.trashed, [])
        a.handle("응")
        self.assertEqual(sorted(self.ops.trashed), ["a.zip", "b.zip"])


if __name__ == "__main__":
    unittest.main()
