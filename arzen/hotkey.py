"""전역 단축키(어디서든 아르젠 부르기)와 중복 실행 막기. Windows 전용, 표준 라이브러리(ctypes)만 쓴다.

- parse_hotkey("ctrl+alt+a") → (수정키 값, 가상 키 코드). 순수 함수라 어느 OS에서나 테스트 가능.
- HotkeyListener: 별도 스레드에서 RegisterHotKey → 메시지 루프. 눌리면 callback 호출.
- single_instance(): 이미 아르젠 창이 떠 있으면 False.
"""
from __future__ import annotations

import sys
import threading
from typing import Callable

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
ERROR_ALREADY_EXISTS = 183
MUTEX_NAME = "Local\\ARZEN-GUI"

_MODS = {
    "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "컨트롤": MOD_CONTROL,
    "alt": MOD_ALT, "알트": MOD_ALT,
    "shift": MOD_SHIFT, "시프트": MOD_SHIFT,
    "win": MOD_WIN, "windows": MOD_WIN,
}
_KEYS = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "`": 0xC0, "backquote": 0xC0, ";": 0xBA, "/": 0xBF, ".": 0xBE, ",": 0xBC,
}
_KEYS.update({f"f{i}": 0x6F + i for i in range(1, 13)})  # F1=0x70


class HotkeyError(ValueError):
    pass


def parse_hotkey(text: str) -> tuple[int, int]:
    """'ctrl+alt+a' 같은 문자열을 RegisterHotKey 인자로 바꾼다. 수정키가 최소 하나 있어야 한다."""
    parts = [p.strip().lower() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise HotkeyError("단축키가 비어 있어요.")
    *mods, key = parts
    value = 0
    for m in mods:
        if m not in _MODS:
            raise HotkeyError(f"알 수 없는 수정키: {m} (ctrl/alt/shift/win 중 하나)")
        value |= _MODS[m]
    if value == 0:
        raise HotkeyError("ctrl/alt/shift/win 중 하나는 같이 눌러야 해요. (예: ctrl+alt+a)")
    if len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key in _KEYS:
        vk = _KEYS[key]
    else:
        raise HotkeyError(f"알 수 없는 키: {key}")
    return value | MOD_NOREPEAT, vk


class HotkeyListener:
    """전역 단축키를 등록하고, 눌리면 callback()을 (리스너 스레드에서) 부른다."""

    HOTKEY_ID = 0xA12E

    def __init__(self, hotkey: str, callback: Callable[[], None]) -> None:
        self.mods, self.vk = parse_hotkey(hotkey)
        self.hotkey = hotkey
        self.callback = callback
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self.error: str | None = None
        self._thread: threading.Thread | None = None

    def start(self, timeout: float = 2.0) -> bool:
        """등록에 성공하면 True. 실패하면 self.error에 이유."""
        if sys.platform != "win32":
            self.error = "Windows에서만 쓸 수 있어요."
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.error is None and self._thread_id is not None

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        if not user32.RegisterHotKey(None, self.HOTKEY_ID, self.mods, self.vk):
            self.error = f"{self.hotkey} 단축키를 등록하지 못했어요 (다른 프로그램이 쓰는 중일 수 있어요)."
            self._ready.set()
            return
        self._thread_id = kernel32.GetCurrentThreadId()
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)

    def stop(self) -> None:
        if self._thread_id is not None and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread_id = None


_mutex = None  # 프로세스가 살아 있는 동안 핸들을 쥐고 있어야 한다


def single_instance() -> bool:
    """이 PC에서 아르젠 창이 처음 뜨는 거면 True. Windows가 아니면 항상 True."""
    global _mutex
    if sys.platform != "win32":
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    return kernel32.GetLastError() != ERROR_ALREADY_EXISTS
