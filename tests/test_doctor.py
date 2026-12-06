"""설치 점검 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from arzen.doctor import FAIL, OK, WARN, detect_backend, recommend_model, report, run_checks


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.folders = {}
        for k in ["desktop", "documents", "downloads"]:
            p = self.root / "user" / k
            p.mkdir(parents=True)
            self.folders[k] = p

    def tearDown(self):
        self.tmp.cleanup()

    def make_install(self, dlls=("ggml-vulkan.dll",), model=True):
        d = self.root / "tools" / "llama.cpp"
        d.mkdir(parents=True)
        for name in ("llama-server.exe", "llama-server", *dlls):
            (d / name).write_text("")
        if model:
            (self.root / "models").mkdir()
            (self.root / "models" / "Qwen3-4B-Q4_K_M.gguf").write_bytes(b"0" * 1024)

    def statuses(self, checks):
        return {c.title: c.status for c in checks}

    def test_empty_install(self):
        checks = run_checks(self.root, self.folders, gpu=None, server=False)
        s = self.statuses(checks)
        self.assertEqual(s["llama.cpp"], FAIL)
        self.assertEqual(s["모델"], FAIL)
        self.assertEqual(s["바탕화면 폴더"], OK)
        self.assertIn("고쳐야 할 항목 2개", report(checks))

    def test_ready_laptop(self):
        self.make_install()
        checks = run_checks(self.root, self.folders, gpu=None, server=False)
        self.assertFalse([c for c in checks if c.status == FAIL])
        llama = next(c for c in checks if c.title == "llama.cpp")
        self.assertIn("Vulkan", llama.detail)

    def test_nvidia_with_wrong_build_warns(self):
        self.make_install(dlls=("ggml-vulkan.dll",))
        gpu = {"name": "RTX 4070 SUPER", "vram_gb": 12.0}
        checks = run_checks(self.root, self.folders, gpu=gpu, server=False)
        self.assertEqual(self.statuses(checks)["llama.cpp 빌드 종류"], WARN)
        model = next(c for c in checks if c.title == "모델")
        self.assertIn("Qwen3-8B", model.detail)

    def test_cuda_without_dlls_warns(self):
        self.make_install(dlls=("ggml-cuda.dll",))
        gpu = {"name": "RTX", "vram_gb": 12.0}
        s = self.statuses(run_checks(self.root, self.folders, gpu=gpu, server=False))
        self.assertEqual(s["CUDA DLL"], WARN)
        self.assertNotIn("llama.cpp 빌드 종류", s)

    def test_onedrive_skill_path_warning(self):
        self.make_install()
        (self.root / "skills").mkdir()
        (self.root / "skills" / "old_skill.py").write_text(
            'import os\nDESCRIPTION="x"\ndef run(a):\n    return os.path.expanduser("~\\\\Desktop")\n', encoding="utf-8")
        (self.root / "skills" / "good_skill.py").write_text(
            'DESCRIPTION="x"\ndef run(a):\n    return a["folders"]["desktop"]\n', encoding="utf-8")
        onedrive = dict(self.folders, desktop=self.root / "user" / "OneDrive" / "desktop")
        onedrive["desktop"].mkdir(parents=True)
        s = self.statuses(run_checks(self.root, onedrive, gpu=None, server=False))
        self.assertEqual(s["기능 old_skill"], WARN)
        self.assertEqual(s["기능 good_skill"], OK)
        s = self.statuses(run_checks(self.root, self.folders, gpu=None, server=False))
        self.assertEqual(s["기능 old_skill"], OK)  # OneDrive가 아니면 문제 없음

    def test_bad_config(self):
        self.make_install()
        (self.root / "config.json").write_text("{깨짐", encoding="utf-8")
        self.assertEqual(self.statuses(run_checks(self.root, self.folders, gpu=None, server=False))["config.json"], FAIL)
        (self.root / "config.json").write_text('{"model_file": "없음.gguf", "오타": 1}', encoding="utf-8")
        s = self.statuses(run_checks(self.root, self.folders, gpu=None, server=False))
        self.assertEqual(s["config.json"], WARN)
        self.assertEqual(s["모델 설정"], FAIL)

    def test_helpers(self):
        self.assertIsNone(detect_backend(self.root / "없음"))
        self.assertIn("8B", recommend_model({"name": "x", "vram_gb": 12}))
        self.assertIn("4B", recommend_model({"name": "x", "vram_gb": 8}))
        self.assertIn("4B", recommend_model(None))
        self.assertEqual(self.statuses(run_checks(self.root, {}, gpu=None, server=False))["사용자 폴더"], WARN)


if __name__ == "__main__":
    unittest.main()
