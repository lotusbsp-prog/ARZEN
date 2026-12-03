"""FILE MANAGER: 허용된 사용자 폴더 안에서만 파일을 보고, 찾고, 열고, 옮기고, 휴지통으로 보낸다.

안전 규칙
- 바탕화면/문서/다운로드/사진/음악/동영상(과 그 하위 폴더) 밖은 접근하지 않는다
- 옮기기·삭제 대상은 승인 전에 실제 파일 목록으로 확정한다 (resolve)
- 옮기기·삭제는 지정한 폴더 바로 아래 '파일'만 대상으로 한다 (하위 폴더·폴더 자체는 제외)
- 삭제는 휴지통으로만 보낸다
"""
from __future__ import annotations

import fnmatch
import os
import shutil
from pathlib import Path

from .apps import normalize
from .system_ops import OpsError, SystemOps

FOLDER_ALIASES = {
    "desktop": ("바탕화면", "바탕 화면", "데스크탑", "데스크톱", "desktop"),
    "documents": ("문서", "내 문서", "documents", "도큐먼트"),
    "downloads": ("다운로드", "다운", "downloads", "download"),
    "pictures": ("사진", "그림", "pictures", "픽처"),
    "music": ("음악", "music"),
    "videos": ("동영상", "비디오", "영상", "videos"),
}
FOLDER_TITLES = {"desktop": "바탕화면", "documents": "문서", "downloads": "다운로드",
                 "pictures": "사진", "music": "음악", "videos": "동영상"}

MAX_TARGETS = 200        # 한 번에 옮기기/삭제할 수 있는 최대 파일 수
MAX_LIST = 30            # 폴더 내용 보기 최대 표시 수
MAX_SEARCH_RESULTS = 20
MAX_SEARCH_SCAN = 30000  # 검색 시 살펴볼 최대 항목 수
MAX_SEARCH_DEPTH = 5
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "appdata"}


def _matches(name: str, pattern: str) -> bool:
    """와일드카드(* ?)가 있으면 패턴 비교, 없으면 이름에 포함되는지 비교 (대소문자 무시)."""
    pattern = pattern.strip()
    if pattern in ("*", "전체", "모두", "다"):
        return True
    if any(c in pattern for c in "*?["):
        return fnmatch.fnmatch(name.lower(), pattern.lower())
    return normalize(pattern) in normalize(name)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n}"


class FileManager:
    def __init__(self, ops: SystemOps) -> None:
        self.ops = ops
        self._roots: dict[str, Path] | None = None

    # --- 폴더 ---
    @property
    def roots(self) -> dict[str, Path]:
        if self._roots is None:
            self._roots = {k: Path(os.path.realpath(v)) for k, v in self.ops.known_folders().items()}
        return self._roots

    def resolve_folder(self, folder: str) -> Path:
        parts = [p for p in folder.replace("\\", "/").split("/") if p.strip()]
        if not parts:
            raise OpsError("폴더 이름이 비어 있어요.")
        head = normalize(parts[0])
        key = next((k for k, names in FOLDER_ALIASES.items()
                    if head in (normalize(n) for n in names)), None)
        if key is None or key not in self.roots:
            raise OpsError(f"'{parts[0]}'은(는) 접근할 수 있는 폴더가 아니에요. "
                           f"(가능: {', '.join(FOLDER_TITLES.values())})")
        root = self.roots[key]
        target = Path(os.path.realpath(root.joinpath(*parts[1:])))
        if not self._inside_roots(target):
            raise OpsError("허용된 폴더 밖으로는 접근할 수 없어요.")
        if not target.is_dir():
            raise OpsError(f"폴더를 찾을 수 없어요: {self.display(target)}")
        return target

    def _inside_roots(self, path: Path) -> bool:
        real = Path(os.path.realpath(path))
        return any(real == r or r in real.parents for r in self.roots.values())

    def display(self, path: Path) -> str:
        """사용자에게 보여 줄 경로 (예: 다운로드/과제/a.pdf)."""
        real = Path(os.path.realpath(path))
        for key, root in self.roots.items():
            if real == root or root in real.parents:
                rel = real.relative_to(root).as_posix()
                return FOLDER_TITLES[key] + ("" if rel == "." else "/" + rel)
        return str(path)

    # --- 읽기 ---
    def list_folder(self, folder: str) -> str:
        base = self.resolve_folder(folder)
        entries = sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        entries = [e for e in entries if not e.name.startswith(".") and e.name.lower() != "desktop.ini"]
        if not entries:
            return f"{self.display(base)} 폴더가 비어 있어요."
        lines = [f"{self.display(base)} ({len(entries)}개)"]
        for e in entries[:MAX_LIST]:
            lines.append(f"  [폴더] {e.name}" if e.is_dir() else f"  {e.name} ({_size(e.stat().st_size)})")
        if len(entries) > MAX_LIST:
            lines.append(f"  … 외 {len(entries) - MAX_LIST}개")
        return "\n".join(lines)

    def search(self, query: str, folder: str | None = None) -> str:
        bases = [self.resolve_folder(folder)] if folder else list(self.roots.values())
        found: list[Path] = []
        scanned = 0
        for base in bases:
            base_depth = len(base.parts)
            for dirpath, dirnames, filenames in os.walk(base):
                depth = len(Path(dirpath).parts) - base_depth
                dirnames[:] = [d for d in dirnames
                               if not d.startswith(".") and d.lower() not in _SKIP_DIRS
                               and depth < MAX_SEARCH_DEPTH]
                for name in filenames:
                    scanned += 1
                    if _matches(name, query):
                        found.append(Path(dirpath) / name)
                if len(found) >= MAX_SEARCH_RESULTS or scanned >= MAX_SEARCH_SCAN:
                    break
            if len(found) >= MAX_SEARCH_RESULTS or scanned >= MAX_SEARCH_SCAN:
                break
        if not found:
            return f"'{query}'에 맞는 파일을 찾지 못했어요."
        lines = [f"'{query}' 검색 결과 {len(found)}개" + (" (일부만 표시)" if len(found) >= MAX_SEARCH_RESULTS else "")]
        lines += [f"  {self.display(p)}" for p in found[:MAX_SEARCH_RESULTS]]
        return "\n".join(lines)

    # --- 대상 확정 ---
    def match_files(self, folder: str, pattern: str, exclude: str | None = None) -> list[Path]:
        base = self.resolve_folder(folder)
        files = sorted(
            (p for p in base.iterdir()
             if p.is_file() and not p.is_symlink() and p.name.lower() != "desktop.ini"
             and _matches(p.name, pattern) and not (exclude and _matches(p.name, exclude))),
            key=lambda p: p.name.lower(),
        )
        if not files:
            raise OpsError("조건에 맞는 파일이 없어요.")
        if len(files) > MAX_TARGETS:
            raise OpsError(f"대상이 {len(files)}개로 너무 많아요. (최대 {MAX_TARGETS}개) 조건을 좁혀 주세요.")
        return files

    def find_one(self, folder: str, name: str) -> Path:
        base = self.resolve_folder(folder)
        files = [p for p in base.iterdir() if p.is_file()]
        exact = [p for p in files if p.name.lower() == name.lower() or p.stem.lower() == name.lower()]
        if len(exact) == 1:
            return exact[0]
        partial = [p for p in files if _matches(p.name, name)]
        if len(partial) == 1:
            return partial[0]
        if not partial:
            raise OpsError(f"{self.display(base)}에서 '{name}' 파일을 찾지 못했어요.")
        names = ", ".join(p.name for p in partial[:5])
        raise OpsError(f"'{name}'에 맞는 파일이 여러 개예요: {names}. 정확한 이름을 말해 주세요.")

    # --- 변경 ---
    def open(self, path: Path) -> None:
        self._check(path)
        self.ops.start(str(path))

    def move(self, files: list[Path], dest: Path) -> list[str]:
        if not self._inside_roots(dest) or not dest.is_dir():
            raise OpsError("옮길 폴더가 올바르지 않아요.")
        problems = []
        for f in files:
            self._check(f)
            target = dest / f.name
            if target.exists():
                problems.append(f"{f.name}: 같은 이름 파일이 이미 있어서 건너뜀")
                continue
            shutil.move(str(f), str(target))
        return problems

    def trash(self, files: list[Path]) -> None:
        for f in files:
            self._check(f)
        self.ops.trash(files)

    def _check(self, path: Path) -> None:
        if not self._inside_roots(path):
            raise OpsError("허용된 폴더 밖의 파일이에요.")
