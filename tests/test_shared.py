"""여러 PC 데이터 공유(data_dir) 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from arzen.app import build_session
from arzen.config import Settings
from arzen.doctor import FAIL, OK, run_checks
from arzen.memory.store import KST
from arzen.shared import LOCK_NAME, acquire_lock, migrate, release_lock, resolve_paths
from tests.test_actions import EchoBackend


class PathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "ARZEN"
        self.cloud = Path(self.tmp.name) / "OneDrive"
        self.root.mkdir()
        self.cloud.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_is_local(self):
        p = resolve_paths(self.root, "data")
        self.assertFalse(p.shared)
        self.assertEqual(p.memory_db, self.root / "data" / "arzen.db")
        self.assertEqual(p.skills, self.root / "skills")

    def test_env_var_shared(self):
        with mock.patch.dict(os.environ, {"OneDrive": str(self.cloud)}):
            p = resolve_paths(self.root, "%OneDrive%/ARZEN-data" if os.name != "nt" else r"%OneDrive%\ARZEN-data")
        self.assertTrue(p.shared)
        self.assertEqual(p.data, self.cloud / "ARZEN-data")
        self.assertEqual(p.skills, self.cloud / "ARZEN-data" / "skills")
        self.assertEqual(p.actions_log, self.root / "data" / "actions.log")  # 실행 기록은 PC별

    def test_missing_env_var(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                resolve_paths(self.root, "%NoSuchVar%/x")

    def test_migrate_copies_without_overwrite(self):
        (self.root / "data").mkdir()
        (self.root / "data" / "todos.json").write_text("local", encoding="utf-8")
        (self.root / "data" / "arzen.db").write_text("db", encoding="utf-8")
        (self.root / "skills").mkdir()
        (self.root / "skills" / "make_date_folder.py").write_text("code", encoding="utf-8")
        (self.root / "skills" / "registry.json").write_text("{}", encoding="utf-8")
        p = resolve_paths(self.root, str(self.cloud / "shared"))
        (self.cloud / "shared").mkdir()
        (self.cloud / "shared" / "todos.json").write_text("cloud", encoding="utf-8")  # 다른 PC가 먼저 올린 것
        copied = migrate(self.root, p)
        self.assertIn("arzen.db", copied)
        self.assertNotIn("todos.json", copied)
        self.assertEqual((p.data / "todos.json").read_text(encoding="utf-8"), "cloud")
        self.assertTrue((p.skills / "make_date_folder.py").exists())
        self.assertEqual(migrate(self.root, p), [])  # 두 번째는 복사할 게 없음


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "ARZEN"
        root.mkdir()
        self.paths = resolve_paths(root, str(Path(self.tmp.name) / "shared"))
        self.now = datetime(2026, 12, 5, 21, 0, tzinfo=KST)

    def tearDown(self):
        self.tmp.cleanup()

    def test_other_pc_warning(self):
        self.assertIsNone(acquire_lock(self.paths, self.now, host="노트북"))
        w = acquire_lock(self.paths, self.now + timedelta(minutes=5), host="메인PC")
        self.assertIn("다른 PC(노트북)", w)
        self.assertIsNone(acquire_lock(self.paths, self.now + timedelta(minutes=6), host="메인PC"))  # 내 잠금

    def test_stale_lock_ignored(self):
        acquire_lock(self.paths, self.now, host="노트북")
        self.assertIsNone(acquire_lock(self.paths, self.now + timedelta(days=1), host="메인PC"))

    def test_release_only_own(self):
        acquire_lock(self.paths, self.now, host="노트북")
        release_lock(self.paths, host="메인PC")
        self.assertTrue((self.paths.data / LOCK_NAME).exists())
        release_lock(self.paths, host="노트북")
        self.assertFalse((self.paths.data / LOCK_NAME).exists())


class SessionSharedTest(unittest.TestCase):
    def test_two_pcs_share_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp) / "OneDrive" / "ARZEN-data"
            settings = Settings(data_dir=str(shared), planner_enabled=False)
            notes = []

            class Backend(EchoBackend):
                def stream_chat(self, messages):
                    yield "- 사용자는 막걸리를 만든다" if "장기 기억" in messages[0].content else "답"

            # PC 1: 대화하고 종료
            pc1 = Path(tmp) / "laptop"
            pc1.mkdir()
            s1 = build_session(settings, pc1, Backend(), write=lambda *a, **k: None, notify=notes.append)
            s1.assistant.handle("나 막걸리 만들어")
            s1.close(notify=notes.append)
            self.assertTrue((shared / "arzen.db").exists())
            self.assertFalse((shared / LOCK_NAME).exists())  # 정상 종료 → 잠금 해제
            # PC 2: 같은 기억으로 시작
            pc2 = Path(tmp) / "desktop"
            pc2.mkdir()
            s2 = build_session(settings, pc2, Backend(), write=lambda *a, **k: None, notify=notes.append)
            self.assertIn("막걸리", s2.assistant.conv.memory_context)
            self.assertTrue((shared / LOCK_NAME).exists())
            s2.memory.store.close()
            s1.memory.store.close()

    def test_bad_env_falls_back_to_local(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            notes = []
            s = build_session(Settings(data_dir="%OneDrive%/x", planner_enabled=False), Path(tmp),
                              EchoBackend(), write=lambda *a, **k: None, notify=notes.append)
            self.assertTrue(any("data 폴더를 대신" in n for n in notes))
            self.assertFalse(s.paths.shared)
            s.memory.store.close()


class DoctorSharedTest(unittest.TestCase):
    def test_shared_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ARZEN"
            root.mkdir()
            (root / "config.json").write_text(json.dumps({"data_dir": str(Path(tmp) / "cloud")}), encoding="utf-8")
            checks = {c.title: c for c in run_checks(root, {}, gpu=None, server=False)}
            self.assertEqual(checks["데이터 위치(공유)"].status, OK)
            self.assertIn("아직 비어 있음", checks["데이터 위치(공유)"].detail)
            (root / "config.json").write_text(json.dumps({"data_dir": "%NoSuchVarX%/a"}), encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                checks = {c.title: c for c in run_checks(root, {}, gpu=None, server=False)}
            self.assertEqual(checks["데이터 위치"].status, FAIL)


if __name__ == "__main__":
    unittest.main()
