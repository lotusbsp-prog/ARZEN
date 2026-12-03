"""ARZEN 터미널(CLI) 실행 파일.

사용법:
    1) scripts\\start_server.bat 실행 (llama-server 켜기)
    2) scripts\\run.bat  (디버그 표시: scripts\\run.bat --debug)
창 화면으로 쓰려면 scripts\\arzen.bat (gui.pyw) 을 실행한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

from arzen.app import build_session, make_backend
from arzen.config import load_settings
from arzen.power import power_status, power_warning

ROOT = Path(__file__).resolve().parent


def main() -> int:
    settings = load_settings(ROOT / "config.json")
    if "--debug" in sys.argv:
        settings.debug = True
    backend = make_backend(settings)

    if not backend.health_check():
        print(f"[오류] llama-server({settings.server_url})가 응답하지 않아요.")
        print("scripts\\start_server.bat 을 먼저 실행하고, 모델 로딩이 끝난 뒤 다시 시도하세요.")
        return 1

    session = build_session(settings, ROOT, backend,
                            alert=lambda m: print(f"\n[알림] {m}\n나> ", end="", flush=True))
    if settings.warmup:
        session.warmup(notify=lambda s: print(s, end="\r" if not s.startswith("[") else "\n", flush=True))
        print(" " * 40, end="\r")
    warning = power_warning(power_status())
    if warning:
        print(f"[안내] {warning}")
    print("아르젠 준비 완료. (/초기화: 현재 대화 문맥 비우기, /종료: 끝내기)")

    try:
        while True:
            try:
                text = input("\n나> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text in ("/종료", "/exit", "/quit"):
                break
            if text in ("/초기화", "/reset"):
                session.assistant.conv.reset()
                print("현재 대화 문맥을 비웠어요. (저장된 기억은 유지)")
                continue
            try:
                session.assistant.handle(text)
            except KeyboardInterrupt:
                print("\n(중단)")
            if session.assistant.exit_requested:
                break
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
