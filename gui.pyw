"""ARZEN 채팅 창 (tkinter).

실행: scripts\\arzen.bat  (또는 pythonw gui.pyw)
- 엔진(llama-server)이 꺼져 있으면 자동으로 켜고, 창을 닫으면 같이 끈다.
- 전역 단축키(기본 Ctrl+Alt+A)로 어디서든 창을 부르고, 다시 누르면 내린다. Esc도 내리기.
- --minimized: 작업 표시줄에 내린 채로 시작, 엔진은 말 걸 때 켬 (Windows 시작 시 자동 실행용)
- engine_idle_minutes(기본 30분) 동안 안 쓰면 대화를 기억으로 정리하고 엔진을 꺼서 VRAM을 돌려준다.
- 화면 코드만 여기 있고, 실제 처리는 arzen/controller.py 가 백그라운드에서 한다.
"""
from __future__ import annotations

import queue
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import tkinter as tk  # noqa: E402
from tkinter import messagebox, scrolledtext  # noqa: E402

from arzen.config import load_settings  # noqa: E402
from arzen.controller import ChatController  # noqa: E402
from arzen.hotkey import HotkeyError, HotkeyListener, single_instance  # noqa: E402

FONT = ("맑은 고딕", 11)
BG, FG, SUB, USER, ACCENT = "#1e1f22", "#e6e6e6", "#9aa0a6", "#8ab4f8", "#3b82f6"
ENGINE_LABELS = {
    "on": ("● 엔진 켜짐", "#4ade80"),
    "starting": ("◐ 엔진 켜는 중", "#facc15"),
    "off": ("○ 엔진 꺼짐", SUB),
    "external": ("● 엔진 켜짐 (외부)", "#4ade80"),
}


class ArzenWindow:
    def __init__(self, root: tk.Tk, controller: ChatController,
                 hotkey: str = "", minimized: bool = False) -> None:
        self.root = root
        self.hotkey = None
        self.minimized_start = minimized
        self.ctl = controller
        self.ready = False
        self.closing = False
        self._line_tag = "arzen"
        self._at_line_start = True

        root.title("ARZEN")
        root.geometry("780x680")
        root.minsize(480, 400)
        root.configure(bg=BG)

        self.log = scrolledtext.ScrolledText(
            root, wrap="word", state="disabled", font=FONT, bg=BG, fg=FG,
            insertbackground=FG, relief="flat", padx=12, pady=10, borderwidth=0,
        )
        self.log.tag_configure("user", foreground=USER, font=(FONT[0], FONT[1], "bold"))
        self.log.tag_configure("arzen", foreground=FG)
        self.log.tag_configure("sys", foreground=SUB)

        # 승인 버튼 (승인 대기 중에만 표시)
        self.approval = tk.Frame(root, bg=BG)
        tk.Label(self.approval, text="이 작업을 실행할까요?", font=FONT, bg=BG, fg=FG).pack(side="left", padx=(12, 8))
        tk.Button(self.approval, text="실행", font=FONT, width=8, bg=ACCENT, fg="white",
                  relief="flat", command=lambda: self.send("응")).pack(side="left", padx=4)
        tk.Button(self.approval, text="취소", font=FONT, width=8, relief="flat",
                  command=lambda: self.send("아니")).pack(side="left", padx=4)

        bottom = tk.Frame(root, bg=BG)
        bottom.pack(fill="x", side="bottom")
        status_row = tk.Frame(bottom, bg=BG)
        status_row.pack(fill="x", side="bottom", padx=12, pady=(0, 6))
        self.engine = tk.Label(status_row, text="", font=(FONT[0], 9), bg=BG, fg=SUB, anchor="e")
        self.engine.pack(side="right")
        self.status = tk.Label(status_row, text="시작하는 중...", font=(FONT[0], 9), bg=BG, fg=SUB, anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        row = tk.Frame(bottom, bg=BG)
        row.pack(fill="x", padx=10, pady=8)
        self.entry = tk.Entry(row, font=FONT, relief="flat", bg="#2b2d31", fg=FG, insertbackground=FG)
        self.entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self.send(self.entry.get()))
        self.button = tk.Button(row, text="보내기", font=FONT, width=8, bg=ACCENT, fg="white",
                                relief="flat", command=lambda: self.send(self.entry.get()))
        self.button.pack(side="right")
        self.bottom = bottom
        # 아래 영역을 먼저 배치해야 창이 작아져도 입력창이 가려지지 않는다
        self.log.pack(fill="both", expand=True)

        self.set_busy(True)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.bind("<Escape>", lambda e: self.root.iconify())
        if minimized:
            root.iconify()
        self._start_hotkey(hotkey)
        self.append("아르젠을 시작하고 있어요. 처음에는 모델을 불러오느라 시간이 좀 걸려요.\n")
        self.ctl.start()
        self.root.after(50, self.poll)

    # --- 입력 ---
    def send(self, text: str) -> None:
        text = text.strip()
        if not text or not self.ready or self.closing:
            return
        self.entry.delete(0, "end")
        if text in ("/초기화", "/reset"):
            self.ctl.session.assistant.conv.reset()
            self.append("(현재 대화 문맥을 비웠어요. 저장된 기억은 유지돼요.)\n")
            return
        if text in ("/종료", "/exit", "/quit"):
            self.on_close()
            return
        self.ctl.submit(text)

    # --- 전역 단축키 ---
    def _start_hotkey(self, hotkey: str) -> None:
        if not hotkey:
            return
        try:
            listener = HotkeyListener(hotkey, lambda: self.ctl.events.put(("summon", None)))
        except HotkeyError as e:
            self.append(f"(단축키 설정 오류: {e})\n")
            return
        if listener.start():
            self.hotkey = listener
            self.append(f"({hotkey.upper()}: 어디서든 아르젠 부르기 / 다시 누르면 내리기)\n")
        elif listener.error and sys.platform == "win32":
            self.append(f"({listener.error})\n")

    def toggle(self) -> None:
        """창이 맨 앞에 있으면 내리고, 아니면 불러온다."""
        focused = self.root.focus_get() is not None and self.root.state() == "normal"
        if focused:
            self.root.iconify()
        else:
            self.show()

    def show(self) -> None:
        if self.ready and not self.closing:
            self.ctl.brief_if_new_day()  # 며칠 켜 둔 채로 쓰면 날짜가 바뀐 뒤 처음 부를 때 브리핑
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        if self.ready and not self.closing:
            self.entry.focus_set()

    def on_close(self) -> None:
        if self.closing:
            return
        self.closing = True
        if self.hotkey:
            self.hotkey.stop()
        self.set_busy(True)
        if not self.ready:  # 시작 도중이거나 시작 실패
            self.ctl.server.stop()
            self.root.destroy()
            return
        self.ctl.shutdown()

    # --- 화면 갱신 ---
    def poll(self) -> None:
        try:
            while True:
                kind, value = self.ctl.events.get_nowait()
                self.handle_event(kind, value)
        except queue.Empty:
            pass
        except tk.TclError:
            return  # 창이 닫힘
        self.root.after(50, self.poll)

    def handle_event(self, kind: str, value) -> None:
        if kind == "text":
            self.append(value)
        elif kind == "status":
            self.status.config(text=value)
        elif kind == "engine":
            text, color = ENGINE_LABELS.get(value, ("", SUB))
            self.engine.config(text=text, fg=color)
        elif kind == "busy":
            self.set_busy(value)
        elif kind == "pending":
            if value:
                self.approval.pack(side="bottom", fill="x", before=self.log, pady=(4, 0))
            else:
                self.approval.pack_forget()
        elif kind == "ready":
            self.ready = True
            if self.ctl.on_demand:
                self.append("아르젠 대기 중. 말을 걸면 엔진을 켜요. (/초기화: 대화 문맥 비우기)\n")
            else:
                self.append("아르젠 준비 완료. (/초기화: 대화 문맥 비우기)\n")
            self.entry.focus_set()
        elif kind == "fatal":
            self.status.config(text="시작 실패")
            self.append(f"[시작 실패]\n{value}\n")
        elif kind == "alert":
            self.append(f"[알림] {value}\n")
            self.status.config(text=f"알림: {value}")
            self.bring_to_front()
        elif kind == "summon":
            self.toggle()
        elif kind == "exit":
            self.on_close()
        elif kind == "closed":
            self.root.destroy()

    def bring_to_front(self) -> None:
        self.show()
        self.root.bell()

    def set_busy(self, busy: bool) -> None:
        state = "disabled" if busy or self.closing else "normal"
        self.entry.config(state=state)
        self.button.config(state=state)
        if not busy and not self.closing:
            self.entry.focus_set()

    def append(self, text: str) -> None:
        self.log.config(state="normal")
        for piece in text.splitlines(keepends=True):
            if self._at_line_start:
                self._line_tag = self._tag_for(piece)
            self.log.insert("end", piece, self._line_tag)
            self._at_line_start = piece.endswith("\n")
        self.log.config(state="disabled")
        self.log.see("end")

    @staticmethod
    def _tag_for(line: str) -> str:
        if line.startswith("나>"):
            return "user"
        if line.startswith(("(", "[", "·")):
            return "sys"
        return "arzen"


def main() -> None:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 고해상도 화면에서 글자 선명하게
    except Exception:
        pass
    settings = load_settings(ROOT / "config.json")
    if not single_instance():
        root = tk.Tk()
        root.withdraw()
        key = settings.hotkey.upper() if settings.hotkey else "작업 표시줄"
        messagebox.showinfo("ARZEN", f"아르젠이 이미 켜져 있어요.\n{key}(으)로 불러 주세요.")
        root.destroy()
        return
    minimized = "--minimized" in sys.argv
    root = tk.Tk()
    # 자동 실행(--minimized)일 때는 엔진을 바로 띄우지 않는다 (말 걸 때 켬 → 부팅 직후 VRAM 아낌)
    controller = ChatController(settings, ROOT, on_demand=settings.engine_on_demand or minimized)
    ArzenWindow(root, controller, hotkey=settings.hotkey, minimized=minimized)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # pythonw로 실행하면 오류가 안 보이므로 파일과 메시지 창으로 남긴다
        log = ROOT / "data" / "gui-error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            messagebox.showerror("ARZEN 오류", f"실행 중 오류가 났어요.\n자세한 내용: {log}")
        except Exception:
            pass
        raise
