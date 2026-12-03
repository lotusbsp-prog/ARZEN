"""CORE(요청 분류·작업 계획) 테스트. 실행: python -m unittest discover tests"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from arzen.chat import Conversation
from arzen.core import ACTION, CHAT, CLARIFY, Planner, Risk, validate
from arzen.core.planner import build_schema
from arzen.llm import LLMBackend, LLMError, LlamaServerBackend, Message


class ValidateTest(unittest.TestCase):
    def test_chat(self):
        self.assertEqual(validate({"type": "chat"}).kind, CHAT)

    def test_single_action(self):
        plan = validate({"type": "action", "actions": [
            {"tool": "app.launch", "args": {"name": " 크롬 "}}]})
        self.assertEqual(plan.kind, ACTION)
        self.assertEqual(plan.actions[0].args, {"name": "크롬"})
        self.assertEqual(plan.max_risk, Risk.CHANGE)
        self.assertIn("프로그램 실행 (name=크롬) [변경]", plan.describe())

    def test_multi_action_and_extra_args_dropped(self):
        plan = validate({"type": "action", "actions": [
            {"tool": "app.terminate", "args": {"name": "디스코드", "force": "yes"}},
            {"tool": "system.time", "args": {}}]})
        self.assertEqual(plan.kind, ACTION)
        self.assertEqual(plan.actions[0].args, {"name": "디스코드"})
        self.assertEqual(len(plan.actions), 2)

    def test_unknown_tool_rejected(self):
        plan = validate({"type": "action", "actions": [
            {"tool": "shell.run", "args": {"cmd": "del *"}}]})
        self.assertEqual(plan.kind, CHAT)
        self.assertTrue(plan.errors)

    def test_partial_invalid_rejects_all(self):
        plan = validate({"type": "action", "actions": [
            {"tool": "app.launch", "args": {"name": "크롬"}},
            {"tool": "app.launch", "args": {}}]})
        self.assertEqual(plan.kind, CHAT)

    def test_bad_url_rejected(self):
        plan = validate({"type": "action", "actions": [
            {"tool": "web.open", "args": {"url": "file:///C:/Windows"}}]})
        self.assertEqual(plan.kind, CHAT)

    def test_clarify(self):
        plan = validate({"type": "clarify", "question": "어떤 프로그램을 끌까요?"})
        self.assertEqual(plan.kind, CLARIFY)
        self.assertEqual(validate({"type": "clarify"}).kind, CHAT)

    def test_garbage(self):
        self.assertEqual(validate({"type": "action", "actions": "크롬"}).kind, CHAT)
        self.assertEqual(validate({}).kind, CHAT)


class JsonBackend(LLMBackend):
    def __init__(self, result=None, fail=False):
        self.result, self.fail, self.calls = result, fail, []

    def stream_chat(self, messages):
        yield ""

    def chat_json(self, messages, schema):
        self.calls.append(messages)
        if self.fail:
            raise LLMError("실패")
        return self.result


class PlannerTest(unittest.TestCase):
    def test_includes_recent_history(self):
        backend = JsonBackend({"type": "action", "actions": [
            {"tool": "app.terminate", "args": {"name": "크롬"}}]})
        history = [Message("user", "크롬 켜줘"), Message("assistant", "[작업 계획] 크롬 실행")]
        plan = Planner(backend).plan("그거 꺼줘", history)
        self.assertEqual(plan.kind, ACTION)
        sent = backend.calls[0][1].content
        self.assertIn("크롬 켜줘", sent)
        self.assertIn("그거 꺼줘", sent)

    def test_failure_falls_back_to_chat(self):
        plan = Planner(JsonBackend(fail=True)).plan("안녕")
        self.assertEqual(plan.kind, CHAT)


class AddExchangeTest(unittest.TestCase):
    def test_records(self):
        saved = []
        conv = Conversation(JsonBackend(), "시스템", on_message=lambda r, c: saved.append((r, c)))
        conv.add_exchange("크롬 켜줘", "[작업 계획] 크롬")
        self.assertEqual(len(conv.history), 2)
        self.assertEqual(saved[0], ("user", "크롬 켜줘"))


class _Handler(BaseHTTPRequestHandler):
    reject_schema = False
    last = {}

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.last = body
        if "response_format" in body and _Handler.reject_schema:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error":"response_format not supported"}')
            return
        content = '<think>\n</think>\n{"type": "action", "actions": [{"tool": "system.time", "args": {}}]}'
        if "response_format" not in body:
            content = "결과: " + content  # 스키마 없이 받으면 앞에 잡문이 붙는 상황 흉내
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        out = {"choices": [{"message": {"content": content}}]}
        self.wfile.write(json.dumps(out, ensure_ascii=False).encode())


class ChatJsonServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_schema_mode(self):
        _Handler.reject_schema = False
        result = LlamaServerBackend(self.url).chat_json([Message("user", "몇 시야")], build_schema())
        self.assertEqual(result["type"], "action")
        self.assertEqual(_Handler.last["response_format"]["type"], "json_schema")
        self.assertFalse(_Handler.last["stream"])

    def test_fallback_when_schema_rejected(self):
        _Handler.reject_schema = True
        try:
            # 거부되면 스트리밍 대화로 다시 요청 → 이 가짜 서버는 스트림을 못 주므로 오류 경로 확인
            with self.assertRaises(LLMError):
                LlamaServerBackend(self.url).chat_json([Message("user", "x")], build_schema())
            self.assertNotIn("response_format", _Handler.last)
        finally:
            _Handler.reject_schema = False


if __name__ == "__main__":
    unittest.main()
