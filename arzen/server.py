"""llama-server 자동 실행·종료 관리.

이미 서버가 켜져 있으면 그대로 쓰고, 꺼져 있으면 직접 띄운다.
직접 띄운 서버만 종료한다 (사용자가 따로 켠 서버는 건드리지 않음).
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .llm import LLMBackend

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class ServerError(RuntimeError):
    pass


class LlamaServerManager:
    def __init__(
        self,
        root: Path,
        server_url: str,
        model_file: str = "",
        ctx_size: int = 8192,
        gpu_layers: int = 99,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    ) -> None:
        self.root = Path(root)
        self.server_url = server_url
        self.model_file = model_file
        self.ctx_size = ctx_size
        self.gpu_layers = gpu_layers
        self._popen = popen
        self.process: subprocess.Popen | None = None
        self.log_path = self.root / "data" / "llama-server.log"

    # --- 찾기 ---
    def find_exe(self) -> Path:
        name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
        exe = self.root / "tools" / "llama.cpp" / name
        if not exe.exists():
            raise ServerError(f"llama-server를 찾을 수 없어요: {exe}")
        return exe

    def find_model(self) -> Path:
        models = self.root / "models"
        if self.model_file:
            path = Path(self.model_file)
            path = path if path.is_absolute() else models / path
            if not path.exists():
                raise ServerError(f"설정한 모델 파일이 없어요: {path}")
            return path
        found = sorted(models.glob("*.gguf")) if models.is_dir() else []
        if not found:
            raise ServerError(f"models 폴더에 .gguf 모델 파일이 없어요: {models}")
        return found[0]

    def command(self) -> list[str]:
        u = urlparse(self.server_url)
        return [
            str(self.find_exe()), "-m", str(self.find_model()), "--jinja",
            "-ngl", str(self.gpu_layers), "-c", str(self.ctx_size),
            "--host", u.hostname or "127.0.0.1", "--port", str(u.port or 8080),
        ]

    # --- 실행/종료 ---
    def ensure_running(
        self,
        backend: LLMBackend,
        on_status: Callable[[str], None] = lambda s: None,
        timeout: float = 300.0,
        poll: float = 0.5,
    ) -> bool:
        """서버가 응답하게 만든다. 이번에 직접 띄웠으면 True."""
        if backend.health_check():
            return False
        cmd = self.command()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        on_status(f"엔진 시작 중... ({Path(cmd[2]).name})")
        log = self.log_path.open("w", encoding="utf-8", errors="replace")
        try:
            self.process = self._popen(
                cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        finally:
            log.close()  # 자식 프로세스는 자기 핸들로 계속 기록한다

        start = time.monotonic()
        while time.monotonic() - start < timeout:
            if self.process.poll() is not None:
                self.process = None
                raise ServerError("엔진이 시작 중에 종료됐어요.\n" + self.log_tail())
            if backend.health_check():
                on_status("엔진 준비 완료")
                return True
            elapsed = int(time.monotonic() - start)
            on_status(f"모델 불러오는 중... {elapsed}초")
            time.sleep(poll)
        self.stop()
        raise ServerError(f"{int(timeout)}초 안에 엔진이 준비되지 않았어요.\n" + self.log_tail())

    def stop(self) -> None:
        proc, self.process = self.process, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    def log_tail(self, lines: int = 8) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])
