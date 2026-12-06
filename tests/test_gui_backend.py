"""엔진 자동 실행 관리자와 GUI 컨트롤러 테스트 (화면 없이). 실행: python -m unittest discover tests"""
from __future__ import annotations

import queue
import tempfile
import unittest
from pathlib import Path

from arzen.app import Session
from arzen.assistant import Assistant
from arzen.chat import Conversation
from arzen.config import Settings
from arzen.controller import ChatController
from arzen.server import LlamaServerManager, ServerError
from tests.test_actions import EchoBackend


class HealthBackend(EchoBackend):
    """health_check가 정해진 횟수 뒤부터 True가 되는 백엔드."""

    def __init__(self, ready_after: int = 0):
        self.calls = 0
        self.ready_after = ready_after

    def health_check(self):
        self.calls += 1
        return self.calls > self.ready_after


class FakeProc:
    def __init__(self, exit_code=None):
        self.exit_code = exit_code
        self.terminated = False

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated = True
        self.exit_code = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.exit_code = -9


class ServerManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "tools" / "llama.cpp").mkdir(parents=True)
        for name in ("llama-server.exe", "llama-server"):
            (self.root / "tools" / "llama.cpp" / name).write_text("")
        (self.root / "models").mkdir()
        (self.root / "models" / "b.gguf").write_text("")
        (self.root / "models" / "a.gguf").write_text("")
        self.launched = []

    def tearDown(self):
        self.tmp.cleanup()

    def manager(self, proc=None, **kw):
        def popen(cmd, **kwargs):
            self.launched.append(cmd)
            return proc or FakeProc()
        return LlamaServerManager(self.root, "http://127.0.0.1:8080", popen=popen, **kw)

    def test_command(self):
        cmd = self.manager().command()
        self.assertTrue(cmd[2].endswith("a.gguf"))  # 이름순 첫 번째
        self.assertIn("--jinja", cmd)
        self.assertEqual(cmd[cmd.index("--port") + 1], "8080")
        cmd = self.manager(model_file="b.gguf").command()
        self.assertTrue(cmd[2].endswith("b.gguf"))

    def test_missing_model(self):
        with self.assertRaises(ServerError):
            self.manager(model_file="none.gguf").command()

    def test_already_running_not_started(self):
        m = self.manager()
        self.assertFalse(m.ensure_running(HealthBackend(0)))
        self.assertEqual(self.launched, [])

    def test_starts_and_waits(self):
        m = self.manager()
        statuses = []
        started = m.ensure_running(HealthBackend(ready_after=3), on_status=statuses.append, poll=0)
        self.assertTrue(started)
        self.assertEqual(len(self.launched), 1)
        self.assertIn("엔진 준비 완료", statuses)
        proc = m.process
        m.stop()
        self.assertTrue(proc.terminated)

    def test_process_dies(self):
        m = self.manager(proc=FakeProc(exit_code=1))
        (self.root / "data").mkdir()
        with self.assertRaises(ServerError) as ctx:
            m.ensure_running(HealthBackend(ready_after=99), poll=0)
        self.assertIn("종료됐어요", str(ctx.exception))

    def test_timeout_stops_process(self):
        proc = FakeProc()
        m = self.manager(proc=proc)
        with self.assertRaises(ServerError):
            m.ensure_running(HealthBackend(ready_after=10**9), timeout=0.05, poll=0.01)
        self.assertTrue(proc.terminated)


class FakeServer:
    def __init__(self):
        self.stopped = False

    def ensure_running(self, backend, on_status=None):
        on_status("엔진 준비 완료")
        return True

    def stop(self):
        self.stopped = True


def drain(q: queue.Queue):
    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            return items


class ControllerTest(unittest.TestCase):
    def make(self, factory=None):
        closed = []

        def default_factory(settings, root, backend, write, notify, **kw):
            a = Assistant(Conversation(EchoBackend(), "시스템"), None, None, write=write)
            s = Session(a, None)
            s.close = lambda notify=print: closed.append(True)
            return s

        server = FakeServer()
        ctl = ChatController(Settings(), Path("."), session_factory=factory or default_factory,
                             server=server, backend=HealthBackend())
        return ctl, server, closed

    def test_full_cycle(self):
        ctl, server, closed = self.make()
        ctl.start().join()
        events = drain(ctl.events)
        self.assertIn(("ready", None), events)
        self.assertEqual(events[-1], ("busy", False))

        ctl.submit("안녕").join()
        events = drain(ctl.events)
        texts = "".join(v for k, v in events if k == "text")
        self.assertIn("나> 안녕", texts)
        self.assertIn("대화 답변", texts)
        self.assertIn(("pending", False), events)

        ctl.shutdown().join()
        events = drain(ctl.events)
        self.assertEqual(events[-1], ("closed", None))
        self.assertTrue(closed)
        self.assertTrue(server.stopped)

    def test_startup_failure(self):
        def broken(*a, **k):
            raise RuntimeError("모델 파일 없음")
        ctl, _, _ = self.make(factory=broken)
        ctl.start().join()
        events = drain(ctl.events)
        self.assertIn(("fatal", "모델 파일 없음"), events)
        self.assertIsNone(ctl.submit("안녕"))  # 세션이 없으면 입력 무시

    def test_handle_exception_reported(self):
        ctl, _, _ = self.make()
        ctl.start().join()
        drain(ctl.events)
        ctl.session.assistant.handle = lambda t: (_ for _ in ()).throw(ValueError("버그"))
        ctl.submit("x").join()
        texts = "".join(v for k, v in drain(ctl.events) if k == "text")
        self.assertIn("[오류] 버그", texts)


if __name__ == "__main__":
    unittest.main()


class MemoryAcrossThreadsTest(unittest.TestCase):
    """GUI에서 난 버그 재현: 시작 스레드에서 연 기억 DB를 다른 스레드에서 사용."""

    def test_real_session_with_memory(self):
        from arzen.app import build_session
        from arzen.llm import LLMBackend

        class Backend(LLMBackend):
            def health_check(self):
                return True

            def stream_chat(self, messages):
                yield "- 사용자가 안녕이라고 인사했다" if "장기 기억" in messages[0].content else "답변"

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(planner_enabled=False, memory_db="data/arzen.db")
            ctl = ChatController(settings, Path(tmp), session_factory=build_session,
                                 server=FakeServer(), backend=Backend())
            ctl.start().join()          # 스레드 A: DB 생성
            ctl.submit("안녕").join()   # 스레드 B: 메시지 저장
            ctl.shutdown().join()       # 스레드 C: 요약·종료
            texts = "".join(v for k, v in drain(ctl.events) if k == "text")
            self.assertNotIn("[오류]", texts)
            self.assertNotIn("SQLite", texts)
            store = ctl.session.memory.store
            self.assertEqual([s.summary for s in store.recent_summaries()], ["- 사용자가 안녕이라고 인사했다"])
            store.close()


class WarmupTest(unittest.TestCase):
    def make_session(self, fail=False):
        from arzen.core import Planner
        from arzen.llm import LLMBackend, LLMError

        class Backend(LLMBackend):
            def __init__(self):
                self.warmed = []

            def stream_chat(self, messages):
                yield "답"

            def warmup(self, messages):
                if fail:
                    raise LLMError("서버 오류")
                self.warmed.append(messages)

        backend = Backend()
        conv = Conversation(backend, "대화 지시문", memory_context="- 기억")
        a = Assistant(conv, Planner(backend), None)
        return Session(a, None), backend

    def test_warms_planner_and_chat_prompts(self):
        session, backend = self.make_session()
        statuses = []
        session.warmup(notify=statuses.append)
        self.assertEqual(len(backend.warmed), 2)
        self.assertIn("요청 분류기", backend.warmed[0][0].content)   # 분류 지시문
        self.assertIn("[이전 대화 기억]", backend.warmed[1][0].content)  # 기억 포함 대화 지시문
        self.assertEqual(statuses[0], "엔진 예열 중... (1/2 명령 분류)")

    def test_failure_does_not_stop_startup(self):
        session, _ = self.make_session(fail=True)
        statuses = []
        session.warmup(notify=statuses.append)
        self.assertTrue(any("예열 실패" in s for s in statuses))

    def test_llama_server_warmup_payload(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from arzen.llm import LlamaServerBackend, Message
        seen = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                seen.update(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"a"}}]}')

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            LlamaServerBackend(f"http://127.0.0.1:{srv.server_address[1]}").warmup([Message("system", "x")])
        finally:
            srv.shutdown()
        self.assertEqual(seen["max_tokens"], 1)
        self.assertFalse(seen["stream"])
        self.assertTrue(seen["cache_prompt"])


class PowerTest(unittest.TestCase):
    def test_warnings(self):
        from arzen.power import PowerStatus, power_warning
        self.assertIsNone(power_warning(None))
        self.assertIsNone(power_warning(PowerStatus(True, 80, False, False)))       # 충전 중
        self.assertIsNone(power_warning(PowerStatus(None, None, False, True)))      # 데스크톱
        self.assertIn("잔량 42%", power_warning(PowerStatus(False, 42, False, False)))
        self.assertIn("절전 모드", power_warning(PowerStatus(True, 90, True, False)))

    def test_short_labels(self):
        from arzen.power import PowerStatus, power_short
        self.assertIsNone(power_short(None))
        self.assertIsNone(power_short(PowerStatus(True, 80, False, False)))
        self.assertIsNone(power_short(PowerStatus(None, None, False, True)))
        self.assertEqual(power_short(PowerStatus(False, 60, False, False)), "배터리 60%")
        self.assertEqual(power_short(PowerStatus(False, None, False, False)), "배터리 사용 중")
        self.assertEqual(power_short(PowerStatus(True, 90, True, False)), "절전 모드")

    def test_controller_shows_warning(self):
        def factory(settings, root, backend, write, notify, **kw):
            return Session(Assistant(Conversation(EchoBackend(), "s"), None, None, write=write), None)
        ctl = ChatController(Settings(warmup=False), Path("."), session_factory=factory,
                             server=FakeServer(), backend=HealthBackend(),
                             power_check=lambda: "배터리로 동작 중이에요",
                             power_label=lambda: "배터리 42%")
        ctl.start().join()
        events = drain(ctl.events)
        self.assertIn(("text", "[안내] 배터리로 동작 중이에요\n"), events)
        self.assertIn(("status", "준비 완료 · 배터리 42%"), events)   # 상태 표시줄은 짧게
        self.assertIn(("engine", "on"), events)
