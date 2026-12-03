"""1단계 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from arzen.chat import Conversation
from arzen.llm import LLMBackend, LLMError, LlamaServerBackend, Message
from arzen.llm.think_filter import ThinkFilter


def run_filter(chunks: list[str]) -> str:
    f = ThinkFilter()
    return "".join(f.feed(c) for c in chunks) + f.flush()


class ThinkFilterTest(unittest.TestCase):
    def test_plain_text(self):
        self.assertEqual(run_filter(["안녕", "하세요"]), "안녕하세요")

    def test_removes_empty_think_block(self):
        self.assertEqual(run_filter(["<think>\n\n</think>\n\n", "안녕"]), "안녕")

    def test_tag_split_across_chunks(self):
        chunks = ["<th", "ink>생각", "중</thi", "nk>", "\n답변"]
        self.assertEqual(run_filter(chunks), "답변")

    def test_think_in_middle(self):
        self.assertEqual(run_filter(["앞 <think>x</think>뒤"]), "앞 뒤")

    def test_lone_angle_bracket_kept(self):
        self.assertEqual(run_filter(["3 <", " 5"]), "3 < 5")


class FakeBackend(LLMBackend):
    def __init__(self, reply="응답", fail=False):
        self.reply = reply
        self.fail = fail
        self.received: list[list[Message]] = []

    def stream_chat(self, messages):
        self.received.append(list(messages))
        if self.fail:
            raise LLMError("연결 실패")
        yield from self.reply


class ConversationTest(unittest.TestCase):
    def test_keeps_context(self):
        backend = FakeBackend()
        conv = Conversation(backend, "시스템")
        conv.ask("첫 질문")
        conv.ask("두번째")
        sent = backend.received[-1]
        self.assertEqual([m.role for m in sent], ["system", "user", "assistant", "user"])
        self.assertEqual(sent[1].content, "첫 질문")

    def test_failed_question_removed(self):
        conv = Conversation(FakeBackend(fail=True), "시스템")
        with self.assertRaises(LLMError):
            conv.ask("질문")
        self.assertEqual(conv.history, [])

    def test_trim_history(self):
        conv = Conversation(FakeBackend(), "시스템", max_history_turns=2)
        for i in range(5):
            conv.ask(f"q{i}")
        self.assertEqual(len(conv.history), 4)
        self.assertEqual(conv.history[0].content, "q3")

    def test_reset(self):
        conv = Conversation(FakeBackend(), "시스템")
        conv.ask("q")
        conv.reset()
        self.assertEqual(conv.history, [])


class _FakeLlamaHandler(BaseHTTPRequestHandler):
    last_payload: dict = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        _FakeLlamaHandler.last_payload = json.loads(self.rfile.read(length))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ["<think>\n\n</think>\n\n", "안녕, ", "난 아르젠이야."]:
            event = {"choices": [{"delta": {"content": piece}}]}
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


class LlamaServerBackendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _FakeLlamaHandler)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_health(self):
        self.assertTrue(LlamaServerBackend(self.url).health_check())

    def test_stream_chat(self):
        backend = LlamaServerBackend(self.url)
        text = backend.chat([Message("user", "누구야?")])
        self.assertEqual(text, "안녕, 난 아르젠이야.")
        payload = _FakeLlamaHandler.last_payload
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(payload["top_k"], 20)
        self.assertEqual(payload["presence_penalty"], 0.5)
        self.assertEqual(payload["messages"][0]["content"], "누구야?")

    def test_server_down(self):
        backend = LlamaServerBackend("http://127.0.0.1:1")
        self.assertFalse(backend.health_check())
        with self.assertRaises(LLMError):
            backend.chat([Message("user", "hi")])


if __name__ == "__main__":
    unittest.main()
