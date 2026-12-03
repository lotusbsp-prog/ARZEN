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
"""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Callable

from .app import Session, build_session, make_backend
from .config import Settings
from .power import power_status, power_warning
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
        self.session: Session | None = None
        self._lock = threading.Lock()  # 한 번에 한 요청만 처리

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
        try:
            if self.settings.auto_start_server:
                self.server.ensure_running(self.backend, on_status=lambda s: self._emit("status", s))
            elif not self.backend.health_check():
                raise ServerError("엔진(llama-server)이 꺼져 있어요. scripts\\start_server.bat 을 먼저 실행하세요.")
            self._emit("status", "기억 불러오는 중...")
            self.session = self._session_factory(
                self.settings, self.root, self.backend,
                write=self._writer, notify=lambda s: self._emit("text", s + "\n"),
                alert=lambda m: self._emit("alert", m),
            )
            if self.settings.warmup:
                self.session.warmup(notify=lambda s: self._emit("status", s))
        except Exception as e:  # 시작 실패는 화면에 그대로 보여 준다
            self._emit("fatal", str(e))
            return
        warning = self._power_check()
        self._emit("status", f"준비 완료 · {warning}" if warning else "준비 완료")
        self._emit("ready", None)
        if warning:
            self._emit("text", f"[안내] {warning}\n")
        self._emit("busy", False)

    def _handle(self, text: str) -> None:
        with self._lock:
            self._emit("busy", True)
            self._emit("text", f"나> {text}\n")
            try:
                self.session.assistant.handle(text)
            except Exception as e:
                self._emit("text", f"\n[오류] {e}\n")
            finally:
                self._emit("pending", self.session.assistant.pending is not None)
                self._emit("busy", False)
                if self.session.assistant.exit_requested:
                    self._emit("exit", None)

    def _shutdown(self) -> None:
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
