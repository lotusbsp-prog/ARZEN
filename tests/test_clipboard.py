"""클립보드 도구: 복사한 글 요약·설명, 직전 답변 복사."""
from __future__ import annotations

import unittest

from arzen.actions import ActionEngine, OpsError
from arzen.actions.engine import CLIPBOARD_MAX_CHARS
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.core.planner import PLANNER_PROMPT
from tests.test_actions import FakeOps, ScriptedPlanner, plan_of
from tests.test_recall import RecordingBackend


class ClipOps(FakeOps):
    def __init__(self, clip=""):
        super().__init__()
        self.clip = clip

    def get_clipboard(self):
        return self.clip

    def set_clipboard(self, text):
        self.clip = text


class ClipboardTest(unittest.TestCase):
    def make(self, clip=""):
        out = []
        ops = ClipOps(clip)
        backend = RecordingBackend()
        conv = Conversation(backend, "시스템")
        planner = ScriptedPlanner({
            "복사한 거 요약해줘": plan_of(("clipboard.read", {})),
            "방금 답변 복사해줘": plan_of(("clipboard.write", {})),
            "이거 복사해: 안녕": plan_of(("clipboard.write", {"text": "안녕"})),
        })
        a = Assistant(conv, planner, ActionEngine(ops),
                      write=lambda *x, **k: out.append("".join(map(str, x))))
        return a, ops, conv, backend, out

    def test_read_goes_to_chat_with_context(self):
        a, _, conv, backend, _ = self.make("오늘 회의에서 예산을 20% 줄이기로 했다.")
        a.handle("복사한 거 요약해줘")
        sent = backend.sent[-1][-1].content
        self.assertIn("복사해 둔 글", sent)
        self.assertIn("예산을 20% 줄이기로", sent)
        self.assertTrue(sent.endswith("복사한 거 요약해줘"))
        self.assertEqual(conv.history[-2].content, "복사한 거 요약해줘")  # 기록엔 질문만 (클립보드 원문 X)

    def test_empty_clipboard(self):
        a, _, _, backend, out = self.make("   ")
        a.handle("복사한 거 요약해줘")
        self.assertEqual(backend.sent, [])
        self.assertIn("복사된 글이 없어요", "".join(out))

    def test_long_clipboard_is_cut(self):
        engine = ActionEngine(ClipOps("가" * (CLIPBOARD_MAX_CHARS + 500)))
        text = engine.read_clipboard()
        self.assertIn("앞 3000자만", text)
        self.assertLess(len(text), CLIPBOARD_MAX_CHARS + 100)

    def test_write_last_reply(self):
        a, ops, conv, _, out = self.make()
        conv.add_exchange("막걸리 비율 알려줘", "쌀 1kg에 누룩 150g이에요.")
        a.handle("방금 답변 복사해줘")
        self.assertEqual(ops.clip, "쌀 1kg에 누룩 150g이에요.")
        self.assertIn("클립보드에 복사했어요", "".join(out))

    def test_write_skips_action_results(self):
        a, ops, conv, _, _ = self.make()
        conv.add_exchange("질문", "진짜 답변")
        conv.add_exchange("몇 시야", "[실행 결과]\n지금은 6시예요.")
        a.handle("방금 답변 복사해줘")
        self.assertEqual(ops.clip, "진짜 답변")

    def test_write_given_text_and_nothing_to_copy(self):
        a, ops, _, _, out = self.make()
        a.handle("이거 복사해: 안녕")
        self.assertEqual(ops.clip, "안녕")
        a2, ops2, _, _, out2 = self.make("원래 내용")
        a2.handle("방금 답변 복사해줘")                    # 직전 답변이 없음
        self.assertEqual(ops2.clip, "원래 내용")           # 클립보드는 그대로
        self.assertIn("복사할 글이 없어요", "".join(out2))

    def test_unsupported_env(self):
        with self.assertRaises(OpsError):
            ActionEngine(FakeOps()).read_clipboard()

    def test_planner_knows_tools(self):
        self.assertIn("clipboard.read", PLANNER_PROMPT)
        self.assertIn("방금 복사한 거 요약해줘", PLANNER_PROMPT)


if __name__ == "__main__":
    unittest.main()
