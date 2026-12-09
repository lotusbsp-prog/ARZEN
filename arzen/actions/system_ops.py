"""운영체제 호출 계층.

ACTION ENGINE은 이 인터페이스만 사용한다. Windows 실제 구현과
테스트용 가짜 구현을 갈아끼울 수 있다.
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
import webbrowser
from abc import ABC, abstractmethod
from pathlib import Path


class OpsError(Exception):
    pass


KNOWN_FOLDER_NAMES = {
    "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads",
    "pictures": "Pictures", "music": "Music", "videos": "Videos",
}
# Windows Known Folder ID (OneDrive로 옮긴 바탕화면/문서도 실제 위치를 돌려준다)
KNOWN_FOLDER_IDS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}

# 휴지통 이동: 경로는 명령문이 아니라 환경변수로 전달 (경로 문자열이 명령으로 해석되지 않게)
_TRASH_PS = (
    "Add-Type -AssemblyName Microsoft.VisualBasic; "
    "$failed = 0; "
    "foreach ($p in ($env:ARZEN_TARGETS -split \"`n\")) { "
    "  if (-not $p) { continue }; "
    "  try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p, 'OnlyErrorDialogs', 'SendToRecycleBin') } "
    "  catch { $failed++ } "
    "}; exit $failed"
)


class SystemOps(ABC):
    @abstractmethod
    def start(self, target: str, args: tuple[str, ...] = ()) -> None:
        """파일/URI/등록 이름을 실행. 실패하면 OpsError."""

    @abstractmethod
    def open_url(self, url: str) -> None: ...

    @abstractmethod
    def kill(self, image_name: str) -> bool:
        """프로세스 종료 요청. 해당 프로세스가 없으면 False."""

    @abstractmethod
    def list_processes(self) -> list[str]:
        """실행 중인 프로세스 이름 목록."""

    @abstractmethod
    def shortcuts(self) -> list[Path]:
        """시작 메뉴 바로가기 파일 목록."""

    def known_folders(self) -> dict[str, Path]:
        """사용자 폴더 위치. 기본값은 홈 폴더 아래 영문 이름."""
        home = Path.home()
        return {k: home / v for k, v in KNOWN_FOLDER_NAMES.items()}

    def trash(self, paths: list[Path]) -> None:
        """파일들을 휴지통으로 보낸다."""
        raise OpsError("이 환경은 휴지통을 지원하지 않아요.")

    def volume_key(self, action: str, presses: int) -> None:
        """볼륨 키를 누른다. action: up/down/mute."""
        raise OpsError("이 환경은 볼륨 조절을 지원하지 않아요.")

    def media_key(self, action: str) -> None:
        """미디어 키를 누른다. action: play_pause/next/prev."""
        raise OpsError("이 환경은 미디어 조작을 지원하지 않아요.")

    def beep(self) -> None:
        """알림 소리."""

    def system_stats(self) -> dict:
        """컴퓨터 상태. 키(있는 것만): cpu(%), mem_used/mem_total(바이트),
        disks[(드라이브, 남은, 전체)], power(PowerStatus), gpus[(이름, 사용MB, 전체MB, 사용률%)]"""
        raise OpsError("이 환경은 컴퓨터 상태 확인을 지원하지 않아요.")

    def get_clipboard(self) -> str:
        """클립보드의 글자. 글자가 아니면(그림 등) 빈 문자열."""
        raise OpsError("이 환경은 클립보드를 지원하지 않아요.")

    def set_clipboard(self, text: str) -> None:
        raise OpsError("이 환경은 클립보드를 지원하지 않아요.")


class WindowsOps(SystemOps):
    _NO_WINDOW = 0x08000000                  # CREATE_NO_WINDOW
    _DETACHED = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

    def start(self, target: str, args: tuple[str, ...] = ()) -> None:
        if target.startswith("uri:"):
            self._startfile(target[4:])
            return
        if target.startswith("shell:"):
            self._startfile(target[6:])
            return
        path = Path(os.path.expandvars(target))
        if not path.exists():
            raise OpsError(f"파일 없음: {path}")
        if args:
            try:
                subprocess.Popen(
                    [str(path), *args], creationflags=self._DETACHED, close_fds=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError as e:
                raise OpsError(str(e)) from e
        else:
            self._startfile(str(path))

    @staticmethod
    def _startfile(target: str) -> None:
        try:
            os.startfile(target)  # type: ignore[attr-defined]  (Windows 전용)
        except OSError as e:
            raise OpsError(f"{target}: {e}") from e

    def open_url(self, url: str) -> None:
        if not webbrowser.open(url):
            raise OpsError("브라우저를 열지 못했어요.")

    def kill(self, image_name: str) -> bool:
        # /F 없이 종료 요청 (프로그램이 정상 종료 절차를 밟게 함)
        r = subprocess.run(
            ["taskkill", "/IM", image_name], capture_output=True,
            creationflags=self._NO_WINDOW,
        )
        return r.returncode == 0

    def list_processes(self) -> list[str]:
        r = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
            creationflags=self._NO_WINDOW,
        )
        text = r.stdout.decode("mbcs" if sys.platform == "win32" else "utf-8", errors="replace")
        names = []
        for row in csv.reader(io.StringIO(text)):
            if row:
                names.append(row[0])
        return names

    def shortcuts(self) -> list[Path]:
        roots = [
            Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
        ]
        found: list[Path] = []
        for root in roots:
            if root.is_dir():
                found += [p for p in root.rglob("*") if p.suffix.lower() in (".lnk", ".url")]
        return found

    def known_folders(self) -> dict[str, Path]:
        folders = super().known_folders()
        for key, guid in KNOWN_FOLDER_IDS.items():
            path = _known_folder_windows(guid)
            if path:
                folders[key] = path
        return folders

    _VK = {"mute": 0xAD, "down": 0xAE, "up": 0xAF,               # VK_VOLUME_MUTE / DOWN / UP
           "next": 0xB0, "prev": 0xB1, "play_pause": 0xB3}       # VK_MEDIA_NEXT / PREV / PLAY_PAUSE

    @staticmethod
    def _press(vk: int, presses: int = 1) -> None:
        import ctypes
        for _ in range(presses):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP

    def volume_key(self, action: str, presses: int) -> None:
        self._press(self._VK[action], presses)

    def media_key(self, action: str) -> None:
        self._press(self._VK[action])

    def beep(self) -> None:
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

    # --- 컴퓨터 상태 ---
    def system_stats(self) -> dict:
        stats: dict = {}
        for key, fn in (("cpu", self._cpu_percent), ("mem", self._memory),
                        ("disks", self._disks), ("gpus", self._gpus)):
            try:
                value = fn()
            except Exception:
                continue  # 하나 실패해도 나머지는 보여 준다
            if key == "mem":
                stats["mem_used"], stats["mem_total"] = value
            elif value is not None:
                stats[key] = value
        from ..power import power_status
        stats["power"] = power_status()
        return stats

    @staticmethod
    def _cpu_percent(interval: float = 0.3) -> float:
        import ctypes
        import time
        from ctypes import wintypes

        def sample():
            idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
            as_int = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime  # noqa: E731
            return as_int(idle), as_int(kernel), as_int(user)

        i1, k1, u1 = sample()
        time.sleep(interval)
        i2, k2, u2 = sample()
        total = (k2 - k1) + (u2 - u1)  # kernel 시간에 idle 시간이 포함돼 있다
        return 0.0 if total <= 0 else max(0.0, min(100.0, (1 - (i2 - i1) / total) * 100))

    @staticmethod
    def _memory() -> tuple[int, int]:
        import ctypes
        from ctypes import wintypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(m)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            raise OSError("GlobalMemoryStatusEx 실패")
        return m.ullTotalPhys - m.ullAvailPhys, m.ullTotalPhys

    @staticmethod
    def _disks() -> list[tuple[str, int, int]]:
        import ctypes
        import shutil
        kernel32 = ctypes.windll.kernel32
        mask = kernel32.GetLogicalDrives()
        disks = []
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = f"{chr(65 + i)}:\\"
            if kernel32.GetDriveTypeW(root) != 3:  # DRIVE_FIXED (내장 디스크)만
                continue
            try:
                usage = shutil.disk_usage(root)
            except OSError:
                continue
            disks.append((root[:2], usage.free, usage.total))
        return disks

    def _gpus(self) -> list[tuple[str, int, int, int]] | None:
        import shutil
        if not shutil.which("nvidia-smi"):
            return None
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, creationflags=self._NO_WINDOW,
        ).stdout
        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 4:
                gpus.append((parts[0], int(float(parts[1])), int(float(parts[2])), int(float(parts[3]))))
        return gpus or None

    # --- 클립보드 (ctypes, 유니코드 글자만) ---
    _CF_UNICODETEXT = 13

    @staticmethod
    def _clip_api():
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        return ctypes, user32, kernel32

    def _open_clipboard(self, user32) -> None:
        import time
        for _ in range(10):  # 다른 프로그램이 잠깐 잡고 있을 수 있다
            if user32.OpenClipboard(None):
                return
            time.sleep(0.05)
        raise OpsError("클립보드를 열 수 없어요. 잠시 뒤 다시 시도해 주세요.")

    def get_clipboard(self) -> str:
        ctypes, user32, kernel32 = self._clip_api()
        self._open_clipboard(user32)
        try:
            handle = user32.GetClipboardData(self._CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def set_clipboard(self, text: str) -> None:
        ctypes, user32, kernel32 = self._clip_api()
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        handle = kernel32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
        if not handle:
            raise OpsError("클립보드용 메모리를 잡지 못했어요.")
        ptr = kernel32.GlobalLock(handle)
        ctypes.memmove(ptr, data, size)
        kernel32.GlobalUnlock(handle)
        self._open_clipboard(user32)
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(self._CF_UNICODETEXT, handle):
                kernel32.GlobalFree(handle)
                raise OpsError("클립보드에 넣지 못했어요.")
        finally:
            user32.CloseClipboard()

    def trash(self, paths: list[Path]) -> None:
        env = dict(os.environ, ARZEN_TARGETS="\n".join(str(p) for p in paths))
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _TRASH_PS],
            env=env, capture_output=True, creationflags=self._NO_WINDOW,
        )
        remaining = [p for p in paths if p.exists()]
        if remaining:
            raise OpsError(f"휴지통으로 보내지 못한 파일 {len(remaining)}개: {remaining[0].name} 등")


def _known_folder_windows(guid_text: str) -> Path | None:
    import ctypes
    import uuid
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    u = uuid.UUID(guid_text)
    g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    out = ctypes.c_wchar_p()
    try:
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out))
    except (AttributeError, OSError):
        return None
    if hr != 0 or not out.value:
        return None
    path = Path(out.value)
    ctypes.windll.ole32.CoTaskMemFree(out)
    return path


def default_ops() -> SystemOps:
    if sys.platform != "win32":
        raise OpsError("ACTION ENGINE은 현재 Windows만 지원해요.")
    return WindowsOps()
