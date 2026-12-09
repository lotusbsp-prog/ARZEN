"""컴퓨터 상태 확인 (system.info)."""
import unittest

from arzen.actions import ActionEngine
from arzen.actions.engine import format_stats
from arzen.core.planner import PLANNER_PROMPT
from arzen.power import PowerStatus
from tests.test_actions import FakeOps, plan_of

GB = 1024 ** 3
STATS = {
    "cpu": 23.4,
    "mem_used": 6 * GB, "mem_total": 16 * GB,
    "disks": [("C:", 120 * GB, 476 * GB), ("D:", 800 * GB, 931 * GB)],
    "power": PowerStatus(False, 55, False, False),
    "gpus": [("RTX 4070 SUPER", 3072, 12288, 40)],
}


class StatsOps(FakeOps):
    def system_stats(self):
        return STATS


class FormatTest(unittest.TestCase):
    def test_all(self):
        text = format_stats(STATS)
        for part in ["배터리: 55% (배터리 사용 중)", "CPU 사용률: 23%", "메모리: 6.0GB / 16.0GB 사용 (38%)",
                     "C: 드라이브: 120.0GB 남음 (전체 476.0GB)", "D: 드라이브", "VRAM 3.0 / 12.0GB"]:
            self.assertIn(part, text)

    def test_single_item_korean_names(self):
        self.assertEqual(format_stats(STATS, "램"), "메모리: 6.0GB / 16.0GB 사용 (38%)")
        self.assertTrue(format_stats(STATS, "배터리").startswith("배터리: 55%"))
        self.assertNotIn("CPU", format_stats(STATS, "disk"))
        self.assertIn("CPU", format_stats(STATS, "모르는거"))       # 모르는 항목이면 전부

    def test_desktop_and_missing(self):
        stats = {"power": PowerStatus(None, None, False, True), "cpu": 5.0}
        self.assertIn("배터리: 없음", format_stats(stats, "battery"))
        self.assertIn("NVIDIA 그래픽카드를 찾지 못했어요", format_stats(stats, "gpu"))
        self.assertNotIn("그래픽카드", format_stats(stats))           # 전부 볼 땐 없는 건 생략
        self.assertIn("충전기 연결됨, 절전 모드",
                      format_stats({"power": PowerStatus(True, 90, True, False)}, "battery"))


class EngineTest(unittest.TestCase):
    def test_runs_without_approval(self):
        engine = ActionEngine(StatsOps())
        plan = plan_of(("system.info", {"item": "cpu"}))
        report = engine.run(plan, None)
        self.assertTrue(report.results[0].ok)
        self.assertEqual(report.results[0].message, "CPU 사용률: 23%")

    def test_unsupported_env(self):
        report = ActionEngine(FakeOps()).run(plan_of(("system.info", {})), None)
        self.assertFalse(report.results[0].ok)
        self.assertIn("지원하지 않아요", report.results[0].message)

    def test_planner_knows_tool(self):
        self.assertIn("system.info", PLANNER_PROMPT)


if __name__ == "__main__":
    unittest.main()
