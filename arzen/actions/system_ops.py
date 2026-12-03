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
