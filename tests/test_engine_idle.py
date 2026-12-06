"""엔진 절약: 필요할 때 켜기(on_demand), 오래 안 쓰면 끄기(idle)."""
import tempfile
import unittest
from pathlib import Path

from arzen.app import build_session
from arzen.config import Settings
from arzen.controller import ChatController
from arzen.llm import LLMBackend, LLMError
from arzen.memory.store import MemoryStore
from tests.test_gui_backend import drain


class SwitchBackend(LLMBackend):
    """엔진이 켜져 있을 때만 답한다."""

    def __init__(self):
        self.alive = False
        self.calls = 0

    def health_check(self):
        return self.alive

    def stream_chat(self, messages):
        if not self.alive:
            raise LLMError("엔진 꺼짐")
        self.calls += 1
        if "장기 기억" in messages[0].content:
            yield "- 사용자가 안녕이라고 인사했다"
        else:
            yield "답변"


class Proc:
    def poll(self):
        return None


class SwitchServer:
    def __init__(self, backend):
        self.backend = backend
        self.process = None
        self.starts = 0
        self.stops = 0

    def ensure_running(self, backend, on_status=None):
        self.starts += 1
        self.backend.alive = True
        self.process = Proc()
        return True

    def stop(self):
        self.stops += 1
        self.backend.alive = False
        self.process = None


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class EngineSavingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.backend = SwitchBackend()
        self.server = SwitchServer(self.backend)
        self.clock = Clock()

    def tearDown(self):
        if getattr(self, "ctl", None) and self.ctl.session and self.ctl.session.memory:
            self.ctl.session.memory.store.close()
        self.tmp.cleanup()

    def make(self, on_demand=True, idle=1):
        settings = Settings(planner_enabled=False, warmup=False, engine_idle_minutes=idle)
        self.ctl = ChatController(settings, self.root, session_factory=build_session,
                                  server=self.server, backend=self.backend,
                                  power_check=lambda: None, power_label=lambda: None, on_demand=on_demand, clock=self.clock)
        self.ctl._spawn = lambda target, *a: target(*a)  # 감시 스레드 없이 바로 실행
        self.ctl._idle_watch = lambda: None
        return self.ctl

    def add_pending_session(self):
        store = MemoryStore(self.root / "data" / "arzen.db")
        sid = store.start_session()
        store.add_message(sid, "user", "안녕")
        store.add_message(sid, "assistant", "안녕하세요")
        store.close()
        return sid

    def test_on_demand_start_waits_for_first_message(self):
        self.add_pending_session()
        ctl = self.make()
        ctl.start()
        events = drain(ctl.events)
        self.assertIn(("ready", None), events)
        self.assertIn(("status", "대기 중 (말 걸면 엔진을 켜요)"), events)
        self.assertIn(("engine", "off"), events)
        self.assertEqual(self.server.starts, 0)
        self.assertEqual(self.backend.calls, 0)          # 지난 대화 요약도 미룸
        store = ctl.session.memory.store
        self.assertEqual(len(store.pending_sessions(exclude=ctl.session.memory.session_id)), 1)

        ctl.submit("안녕")
        texts = "".join(v for k, v in drain(ctl.events) if k == "text")
        self.assertEqual(self.server.starts, 1)
        self.assertIn("엔진을 켜는 중", texts)
        self.assertIn("답변", texts)
        self.assertEqual(store.pending_sessions(exclude=ctl.session.memory.session_id), [])
        self.assertIn("안녕이라고 인사했다", ctl.session.assistant.conv.memory_context)

        ctl.submit("또")                                 # 켜져 있으면 다시 켜지 않음
        self.assertEqual(self.server.starts, 1)

    def test_idle_stops_engine_and_saves_conversation(self):
        ctl = self.make()
        ctl.start()
        ctl.submit("안녕")
        self.assertFalse(ctl.check_idle())               # 아직 1분 안 됨
        self.clock.t += 61
        self.assertTrue(ctl.check_idle())
        self.assertEqual(self.server.stops, 1)
        self.assertFalse(self.backend.alive)
        self.assertEqual(ctl.session.assistant.conv.history, [])
        store = ctl.session.memory.store
        self.assertEqual([s.summary for s in store.recent_summaries()], ["- 사용자가 안녕이라고 인사했다"])
        events = drain(ctl.events)
        self.assertIn("엔진을 껐어요", "".join(v for k, v in events if k == "text"))
        self.assertIn(("engine", "off"), events)
        self.assertFalse(ctl.check_idle())               # 이미 꺼짐

        ctl.submit("다시")                               # 말 걸면 다시 켜짐
        self.assertEqual(self.server.starts, 2)
        events = drain(ctl.events)
        self.assertLess(events.index(("engine", "starting")), events.index(("engine", "on")))
        self.assertTrue(self.backend.alive)

    def test_idle_keeps_engine_when_busy_or_not_ours(self):
        ctl = self.make()
        ctl.start()
        ctl.submit("안녕")
        self.clock.t += 61
        ctl.session.assistant.pending = object()         # 승인 대기 중
        self.assertFalse(ctl.check_idle())
        ctl.session.assistant.pending = None
        self.server.process = None                       # 사용자가 따로 켠 엔진
        self.assertFalse(ctl.check_idle())

    def test_on_demand_with_engine_already_running(self):
        self.add_pending_session()
        self.backend.alive = True                        # 사용자가 start_server.bat 으로 켜 둔 경우
        ctl = self.make()
        ctl.start()
        ctl.submit("안녕")
        self.assertEqual(self.server.starts, 0)
        store = ctl.session.memory.store
        self.assertEqual(store.pending_sessions(exclude=ctl.session.memory.session_id), [])

    def test_idle_zero_never_stops(self):
        ctl = self.make(idle=0)
        ctl.start()
        ctl.submit("안녕")
        self.clock.t += 10 ** 6
        self.assertFalse(ctl.check_idle())

    def test_external_engine_label(self):
        self.backend.alive = True                        # 따로 켜 둔 엔진
        self.server.ensure_running = lambda backend, on_status=None: False
        ctl = self.make(on_demand=False)
        ctl.start()
        events = drain(ctl.events)
        self.assertIn(("engine", "external"), events)
        self.assertIn("자동으로 끄지 않아요", "".join(v for k, v in events if k == "text"))
        ctl.submit("안녕")
        self.clock.t += 61
        self.assertFalse(ctl.check_idle())               # 외부 엔진은 안 끔

        ctl2 = self.make(on_demand=True)                 # 필요할 때 켜기 모드에서도 외부 표시
        ctl2.start()
        self.assertIn(("engine", "external"), drain(ctl2.events))
        ctl2.session.memory.store.close()

    def test_normal_mode_starts_engine_at_once(self):
        ctl = self.make(on_demand=False)
        ctl.start()
        self.assertEqual(self.server.starts, 1)
        events = drain(ctl.events)
        self.assertIn(("engine", "on"), events)
        self.assertNotIn("자동으로 끄지 않아요", "".join(v for k, v in events if k == "text"))


if __name__ == "__main__":
    unittest.main()
