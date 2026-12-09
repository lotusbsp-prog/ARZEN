"""GUI용 컨트롤러: 무거운 작업(엔진 시작, LLM 호출, 기억 정리)을 백그라운드 스레드에서 돌리고
결과를 이벤트 큐로 화면에 전달한다. 화면 코드(tkinter)와 분리돼 있어서 단독으로 테스트할 수 있다.

이벤트 형식: (종류, 값)
- ("text", str)      : 대화창에 출력할 텍스트
- ("status", str)    : 상태 표시줄 문구
- ("busy", bool)     : 처리 중 여부 (입력창 잠금)
- ("pending", bool)  : 승인 대기 여부 (실행/취소 버튼 표시)
- ("ready", None)    : 시작 완료
- ("fatal", str)     : 시작 실패
- ("alert", str)     : 타이머 알림 (창을 앞으로 가져옴)
- ("exit", None)     : 사용자가 "아르젠 꺼줘"라고 함 → 화면이 종료 절차 시작
- ("closed", None)   : 종료 처리 완료 → 창 닫기
- ("engine", str)    : 엔진 상태 "on" / "off" / "starting" / "external"(따로 켜 둔 엔진, 자동으로 안 끔)

엔진 절약 (engine_on_demand / engine_idle_minutes):
- 필요할 때 켜기: 시작할 때 엔진을 띄우지 않고, 첫 메시지에서 켠다.
- 쉬면 끄기: 일정 시간 안 쓰면 대화를 기억으로 정리하고 (직접 띄운) 엔진을 끈다. 다음 메시지에서 다시 켠다.
"""
from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .app import Session, build_session, make_backend
from .config import Settings
from .memory.store import KST
from .power import power_short, power_status, power_warning
from .server import LlamaServerManager, ServerError


class ChatController:
    def __init__(
        self,
        settings: Settings,
        root: Path,
        session_factory: Callable[..., Session] = build_session,
        server: LlamaServerManager | None = None,
        backend=None,
        power_check=lambda: power_warning(power_status()),
        power_label=lambda: power_short(power_status()),
        on_demand: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.backend = backend or make_backend(settings)
        self.server = server or LlamaServerManager(
            root, settings.server_url, settings.model_file,
            settings.ctx_size, settings.gpu_layers,
        )
        self._session_factory = session_factory
        self._power_check = power_check
        self._power_label = power_label
        self.session: Session | None = None
        self._lock = threading.Lock()  # 한 번에 한 요청만 처리
        self.on_demand = settings.engine_on_demand if on_demand is None else on_demand
        self.idle_seconds = max(0, settings.engine_idle_minutes) * 60
        self._clock = clock
        self.last_used = clock()
        self._stop = threading.Event()
        self._deferred = False
        self._briefed_on: str | None = None  # 브리핑을 보여 준 날짜

    # --- 화면 → 컨트롤러 ---
    def start(self) -> threading.Thread:
        return self._spawn(self._startup)

    def submit(self, text: str) -> threading.Thread | None:
        text = text.strip()
        if not text or self.session is None:
            return None
        return self._spawn(self._handle, text)

    def shutdown(self) -> threading.Thread:
        return self._spawn(self._shutdown)

    # --- 백그라운드 작업 ---
    def _startup(self) -> None:
        self._emit("busy", True)
        lazy = self.on_demand and self.settings.auto_start_server
        self._deferred = lazy
        try:
            if lazy:  # 엔진은 첫 메시지에서 (따로 켜 둔 엔진이 있으면 그걸 씀)
                self._emit("engine", "external" if self.backend.health_check() else "off")
            elif self.settings.auto_start_server:
                self._start_engine()
            elif not self.backend.health_check():
                raise ServerError("엔진(llama-server)이 꺼져 있어요. scripts\\start_server.bat 을 먼저 실행하세요.")
            else:
                self._emit("engine", "on")
            self._emit("status", "기억 불러오는 중...")
            extra = {"defer_summary": True} if lazy else {}
            self.session = self._session_factory(
                self.settings, self.root, self.backend,
                write=self._writer, notify=lambda s: self._emit("text", s + "\n"),
                alert=lambda m: self._emit("alert", m), **extra,
            )
            if self.settings.warmup and not lazy:
                self.session.warmup(notify=lambda s: self._emit("status", s))
        except Exception as e:  # 시작 실패는 화면에 그대로 보여 준다
            self._emit("fatal", str(e))
            return
        warning = self._power_check()
        self._emit("status", self._ready_text())
        self._emit("ready", None)
        if warning:
            self._emit("text", f"[안내] {warning}\n")
        if self.idle_seconds and self.settings.auto_start_server and self.backend.health_check() \
                and getattr(self.server, "process", None) is None:
            self._emit("text", "(따로 켜 둔 엔진을 쓰고 있어요. 이 엔진은 안 써도 자동으로 끄지 않아요.)\n")
        self.last_used = self._clock()
        self.brief_if_new_day()
        if self.idle_seconds and self.settings.auto_start_server:
            self._spawn(self._idle_watch)
        self._emit("busy", False)

    def _handle(self, text: str) -> None:
        with self._lock:
            self._emit("busy", True)
            self._emit("text", f"나> {text}\n")
            try:
                self._ensure_engine()
                self.session.assistant.handle(text)
            except Exception as e:
                self._emit("text", f"\n[오류] {e}\n")
            finally:
                self.last_used = self._clock()
                self._emit("pending", self.session.assistant.pending is not None)
                self._emit("busy", False)
                if self.session.assistant.exit_requested:
                    self._emit("exit", None)

    def brief_if_new_day(self, today: str | None = None) -> bool:
        """오늘 아직 브리핑을 안 보여 줬으면 보여 준다 (켤 때, 날짜가 바뀐 뒤 처음 부를 때)."""
        if not self.settings.briefing or self.session is None:
            return False
        engine = self.session.assistant.engine
        if engine is None:
            return False
        today = today or datetime.now(KST).date().isoformat()
        if self._briefed_on == today:
            return False
        self._briefed_on = today
        lines = engine.briefing().splitlines()
        self._emit("text", "\n".join([f"[브리핑] {lines[0]}"] + [f"· {l}" for l in lines[1:]]) + "\n")
        return True

    def _ensure_engine(self) -> None:
        """엔진이 꺼져 있으면 켜고, 미뤄 둔 기억 정리·예열까지 한다."""
        if not self.settings.auto_start_server:
            return
        status = lambda s: self._emit("status", s)  # noqa: E731
        started = False
        if not self.backend.health_check():
            self._emit("text", "(엔진을 켜는 중이에요. 잠시만 기다려 주세요...)\n")
            self._start_engine()
            started = True
        if self._deferred:  # 엔진 없이 시작해서 미뤄 둔 지난 대화 정리
            self.session.catch_up(notify=status)
            self._deferred = False
        if started:
            if self.settings.warmup:
                self.session.warmup(notify=status)
            self._emit("status", self._ready_text())

    def _start_engine(self) -> None:
        self._emit("engine", "starting")
        try:
            started = self.server.ensure_running(self.backend, on_status=lambda s: self._emit("status", s))
        except Exception:
            self._emit("engine", "off")
            raise
        self._emit("engine", "on" if started else "external")

    def _ready_text(self) -> str:
        """상태 표시줄 문구: 짧게. 자세한 안내는 대화창에 한 번만."""
        parts = ["준비 완료" if self.backend.health_check() else "대기 중 (말 걸면 엔진을 켜요)"]
        label = self._power_label()
        if label:
            parts.append(label)
        return " · ".join(parts)

    def check_idle(self) -> bool:
        """오래 안 썼으면 대화를 정리하고 엔진을 끈다. 껐으면 True."""
        if not self.idle_seconds or self.session is None:
            return False
        if getattr(self.server, "process", None) is None:  # 직접 띄운 엔진만 끈다 (사용자가 따로 켠 건 그대로)
            return False
        if self._clock() - self.last_used < self.idle_seconds:
            return False
        if self.session.assistant.pending is not None:  # 승인 대기 중엔 안 끔
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            self._emit("status", "쉬는 중: 대화 정리하는 중...")
            self.session.rest(notify=lambda s: self._emit("status", s))
            self.server.stop()
            self._emit("engine", "off")
            minutes = self.idle_seconds // 60
            self._emit("text", f"({minutes}분 동안 안 써서 엔진을 껐어요. 말 걸면 다시 켜져요.)\n")
            self._emit("status", self._ready_text())
            return True
        finally:
            self._lock.release()

    def _idle_watch(self, interval: float = 30.0) -> None:
        while not self._stop.wait(interval):
            try:
                self.check_idle()
            except Exception as e:  # 감시 스레드가 죽지 않게
                self._emit("text", f"[오류] 엔진 끄기 실패: {e}\n")

    def _shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            self._emit("busy", True)
            self._emit("status", "기억 정리 중...")
            try:
                if self.session:
                    self.session.close(notify=lambda s: self._emit("status", s))
            finally:
                self.server.stop()
                self._emit("closed", None)

    # --- 보조 ---
    def _writer(self, *args, end: str = "\n", sep: str = " ", flush: bool = False) -> None:
        self.events.put(("text", sep.join(str(a) for a in args) + end))

    def _emit(self, kind: str, value) -> None:
        self.events.put((kind, value))

    @staticmethod
    def _spawn(target, *args) -> threading.Thread:
        t = threading.Thread(target=target, args=args, daemon=True)
        t.start()
        return t
