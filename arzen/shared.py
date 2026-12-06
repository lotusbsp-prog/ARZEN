"""여러 PC가 같은 기억·할 일·루틴·만든 기능을 쓰기 위한 데이터 위치 관리.

config.json 의 data_dir 로 위치를 정한다.
- "data" (기본): 이 PC에만 저장. 만든 기능은 저장소의 skills/ 폴더
- "%OneDrive%\\ARZEN-data" 같은 동기화 폴더: 모든 PC가 공유. 만든 기능도 그 안의 skills/ 로
실행 기록·엔진 로그는 PC마다 따로 남는다 (root/data).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .memory.store import KST

LOCK_NAME = "arzen.lock"
LOCK_STALE = timedelta(hours=12)  # 이보다 오래된 잠금은 비정상 종료로 보고 무시
SHARED_FILES = ("arzen.db", "todos.json", "routines.json")


@dataclass(frozen=True)
class Paths:
    shared: bool
    data: Path        # 기억·할 일·루틴
    skills: Path      # 만든 기능
    local: Path       # 이 PC 전용: 실행 기록, 엔진 로그

    @property
    def memory_db(self) -> Path:
        return self.data / "arzen.db"

    @property
    def todos(self) -> Path:
        return self.data / "todos.json"

    @property
    def routines(self) -> Path:
        return self.data / "routines.json"

    @property
    def actions_log(self) -> Path:
        return self.local / "actions.log"


def resolve_paths(root: Path, data_dir: str = "data") -> Paths:
    local = root / "data"
    raw = (data_dir or "data").strip()
    # %OneDrive% 형식(Windows)과 $HOME 형식을 모두 푼다. 없는 변수는 그대로 남겨서 아래에서 오류로 알린다
    expanded = re.sub(r"%([^%]+)%", lambda m: os.environ.get(m.group(1), m.group(0)), raw)
    expanded = os.path.expandvars(os.path.expanduser(expanded))
    if "%" in expanded or "$" in expanded:
        raise ValueError(f"data_dir의 환경변수를 찾을 수 없어요: {raw} (OneDrive가 설치돼 있는지 확인)")
    path = Path(expanded)
    path = path if path.is_absolute() else root / path
    if path.resolve() == local.resolve():
        return Paths(False, local, root / "skills", local)
    return Paths(True, path, path / "skills", local)


def migrate(root: Path, paths: Paths) -> list[str]:
    """공유 폴더를 처음 쓸 때, 이 PC에 있던 데이터를 복사한다. 이미 있는 파일은 덮어쓰지 않는다."""
    if not paths.shared:
        return []
    paths.data.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in SHARED_FILES:
        src, dst = root / "data" / name, paths.data / name
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            copied.append(name)
    old_skills = root / "skills"
    if old_skills.is_dir():
        paths.skills.mkdir(parents=True, exist_ok=True)
        for src in [*old_skills.glob("*.py"), old_skills / "registry.json"]:
            dst = paths.skills / src.name
            if src.exists() and not dst.exists():
                shutil.copy2(src, dst)
                copied.append(f"skills/{src.name}")
    return copied


# ---------------- 동시 사용 경고 ----------------
def _host() -> str:
    return socket.gethostname()


def acquire_lock(paths: Paths, now: datetime | None = None, host: str | None = None) -> str | None:
    """잠금 파일을 남긴다. 다른 PC가 최근에 켜 둔 흔적이 있으면 경고 문장을 돌려준다 (막지는 않음)."""
    if not paths.shared:
        return None
    now = now or datetime.now(KST)
    host = host or _host()
    lock = paths.data / LOCK_NAME
    warning = None
    try:
        info = json.loads(lock.read_text(encoding="utf-8"))
        since = datetime.fromisoformat(info["since"])
        if info.get("host") != host and now - since < LOCK_STALE:
            warning = (f"다른 PC({info.get('host')})에서 {since:%m월 %d일 %H:%M}부터 아르젠이 켜져 있어요. "
                       "두 곳에서 동시에 쓰면 기록이 꼬일 수 있으니 한쪽을 꺼 주세요.")
    except (OSError, ValueError, KeyError):
        pass
    paths.data.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"host": host, "since": now.isoformat(timespec="seconds")}), encoding="utf-8")
    return warning


def release_lock(paths: Paths, host: str | None = None) -> None:
    """내가 건 잠금만 지운다 (다른 PC가 나중에 건 잠금은 그대로)."""
    if not paths.shared:
        return
    lock = paths.data / LOCK_NAME
    try:
        if json.loads(lock.read_text(encoding="utf-8")).get("host") == (host or _host()):
            lock.unlink()
    except (OSError, ValueError):
        pass
