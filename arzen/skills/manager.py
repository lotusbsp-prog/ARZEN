"""스킬: 아르젠이 기존 도구로 못 하는 일을 위해 스스로 작성하는 파이썬 기능.

개발자 모드 규칙
- 새로 만들었거나 코드가 바뀐 스킬은 처음 한 번 사용자 승인 후 실행 (코드 해시로 승인 기록)
- 승인된 해시와 같은 스킬은 이후 승인 없이 실행
- 위험해 보이는 코드(삭제·외부 실행·네트워크 등)는 승인 화면에 경고로 표시
- 스킬은 skills/ 폴더의 파일로 남고, 별도 프로세스에서 시간 제한을 두고 실행
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..actions.system_ops import OpsError
from ..llm import LLMBackend, LLMError, Message
from ..memory.store import KST

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
RUN_TIMEOUT = 60
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
RUNNER = Path(__file__).with_name("runner.py")

# 승인 화면에 경고로 보여 줄 코드 (막지는 않음)
RISKY_CALLS = {
    "remove": "파일 삭제", "unlink": "파일 삭제", "rmtree": "폴더 통째 삭제", "rmdir": "폴더 삭제",
    "system": "명령 실행", "popen": "명령 실행", "Popen": "외부 프로그램 실행", "call": "외부 프로그램 실행",
    "check_output": "외부 프로그램 실행", "startfile": "파일·프로그램 열기",
    "eval": "문자열을 코드로 실행", "exec": "문자열을 코드로 실행", "__import__": "동적 import",
    "urlopen": "네트워크 접속", "rename": "이름 변경/이동", "replace": "덮어쓰기/이동", "move": "이동",
    "write_text": "파일 쓰기", "write_bytes": "파일 쓰기",
}
RISKY_MODULES = {
    "subprocess": "외부 프로그램 실행", "ctypes": "Windows 내부 함수 직접 호출", "socket": "네트워크",
    "urllib": "네트워크", "http": "네트워크", "winreg": "레지스트리(시스템 설정) 접근", "shutil": "파일 복사·이동·삭제",
}

GEN_PROMPT = """너는 Windows용 파이썬 3.12 코드를 작성한다. 출력은 ```python 코드 블록 하나만 쓴다.

반드시 지킬 형식:
- 첫 줄 근처에 DESCRIPTION = "이 기능이 하는 일을 한국어 한 줄로"
- def run(args: dict) -> str: 작업을 수행하고, 결과를 존댓말 한국어 한 문장으로 반환
- 표준 라이브러리만 사용 (pip 설치 필요한 모듈 금지)
- args["input"]: 사용자가 준 추가 정보 문자열 (없으면 빈 문자열)
- args["folders"]: 사용자 폴더 경로 딕셔너리 (desktop, documents, downloads, pictures, music, videos).
  바탕화면은 args["folders"]["desktop"] 처럼 반드시 이것을 쓴다. os.path.expanduser, "C:\\..." 같은 경로를 직접 만들지 않는다
- 파일 삭제, 시스템 설정 변경, 네트워크 접속은 하지 않는다
- 이미 있는 파일을 덮어쓰지 않는다
- 오류가 나면 예외를 그대로 두지 말고 실패 이유를 문장으로 반환한다
- 결과 문장은 사람이 읽기 쉽게: 파일 크기는 KB·MB·GB(소수점 한 자리), 날짜는 "12월 5일 오후 3시" 형식, 경로 대신 파일 이름
- print 하지 않는다"""

GEN_ATTEMPTS = 2  # 형식 오류(문법 오류, run 없음)가 나면 오류를 알려 주고 한 번 더 만든다


@dataclass
class SkillInfo:
    name: str
    path: Path
    description: str
    sha: str
    approved: bool
    warnings: list[str]
    code: str


def _sha(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def inspect_code(code: str) -> tuple[str, list[str]]:
    """구문 검사 + 형식 확인 + 위험 코드 경고. 형식이 틀리면 OpsError."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise OpsError(f"만든 코드에 문법 오류가 있어요 ({e.lineno}번째 줄): {e.msg}") from e
    funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if "run" not in funcs:
        raise OpsError("만든 코드에 run(args) 함수가 없어요.")
    description = ""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "DESCRIPTION" for t in node.targets):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                description = node.value.value.strip()
    warnings: dict[str, None] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                top = n.split(".")[0]
                if top in RISKY_MODULES:
                    warnings[f"{top} 사용: {RISKY_MODULES[top]}"] = None
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in RISKY_CALLS:
                warnings[f"{name}(): {RISKY_CALLS[name]}"] = None
            if name in ("expanduser", "getenv", "home"):
                warnings[f"{name}(): 폴더 경로를 직접 추측함 (OneDrive PC에서는 다른 위치일 수 있음, args['folders'] 권장)"] = None
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            if re.match(r"^[A-Za-z]:[\\/]", v) or re.search(r"(^|[\\/~])(Desktop|Documents|Downloads)([\\/]|$)", v):
                warnings[f"경로 직접 지정 {v[:40]!r} (PC마다 위치가 다를 수 있음, args['folders'] 권장)"] = None
    return description or "(설명 없음)", list(warnings)


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
    code = (m.group(1) if m else text).strip()
    if not code:
        raise OpsError("코드를 만들지 못했어요.")
    return code + "\n"


def _console_python() -> str:
    """창 버전(pythonw)에서 실행돼도 결과를 주고받을 수 있게 같은 폴더의 python.exe를 쓴다."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return sys.executable


class SkillManager:
    def __init__(self, folder: str | Path, backend: LLMBackend | None, folders: dict[str, Path] | None = None,
                 python: str | None = None) -> None:
        self.folder = Path(folder)
        self.backend = backend
        self.folders = {k: str(v) for k, v in (folders or {}).items()}
        self.python = python or _console_python()
        self.registry_path = self.folder / "registry.json"
        self._lock = threading.RLock()

    # --- 승인 기록 ---
    def _registry(self) -> dict:
        try:
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_registry(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.registry_path)

    def approve(self, name: str, sha: str) -> None:
        with self._lock:
            data = self._registry()
            entry = data.setdefault(name, {})
            entry.update(approved_sha=sha, approved_at=datetime.now(KST).isoformat(timespec="seconds"))
            self._save_registry(data)

    # --- 조회 ---
    def path_of(self, name: str) -> Path:
        if not NAME_RE.match(name):
            raise OpsError(f"스킬 이름 형식이 올바르지 않아요: {name!r} (영문 소문자·숫자·밑줄)")
        return self.folder / f"{name}.py"

    def exists(self, name: str) -> bool:
        return self.path_of(name).exists()

    def info(self, name: str) -> SkillInfo:
        path = self.path_of(name)
        if not path.exists():
            raise OpsError(f"'{name}' 기능이 없어요.")
        code = path.read_text(encoding="utf-8")
        description, warnings = inspect_code(code)
        sha = _sha(code)
        approved = self._registry().get(name, {}).get("approved_sha") == sha
        return SkillInfo(name, path, description, sha, approved, warnings, code)

    def list(self) -> list[SkillInfo]:
        if not self.folder.is_dir():
            return []
        out = []
        for p in sorted(self.folder.glob("*.py")):
            try:
                out.append(self.info(p.stem))
            except OpsError:
                continue
        return out

    def describe_all(self) -> str:
        skills = self.list()
        if not skills:
            return "아직 만든 기능이 없어요."
        lines = [f"만든 기능 {len(skills)}개"]
        lines += [f"  {s.name}: {s.description}" + ("" if s.approved else " (승인 전)") for s in skills]
        return "\n".join(lines)

    def prompt_lines(self) -> list[str]:
        return [f"- {s.name}: {s.description}" for s in self.list()]

    # --- 생성 ---
    def _generate(self, request: str) -> str:
        """코드를 만들고 형식을 검사한다. 형식 오류면 오류를 알려 주고 다시 만든다."""
        if self.backend is None:
            raise OpsError("기능을 만들 수 있는 엔진이 없어요.")
        messages = [Message("system", GEN_PROMPT), Message("user", request)]
        last_error: OpsError | None = None
        for _ in range(GEN_ATTEMPTS):
            try:
                reply = self.backend.chat(messages)
            except LLMError as e:
                raise OpsError(f"기능 코드를 만들지 못했어요: {e}") from e
            try:
                code = extract_code(reply)
                inspect_code(code)
                return code
            except OpsError as e:
                last_error = e
                messages += [Message("assistant", reply),
                             Message("user", f"이 코드에 문제가 있어: {e}\n형식을 지켜서 코드 전체를 다시 써 줘.")]
        raise OpsError(f"{GEN_ATTEMPTS}번 시도했지만 올바른 코드를 만들지 못했어요. ({last_error})")

    def _write(self, path: Path, code: str, request: str) -> None:
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            first = request.strip().splitlines()[0][:150]
            header = f"# 아르젠이 자동으로 만든 기능 ({datetime.now(KST):%Y-%m-%d %H:%M})\n# 요청: {first}\n"
            path.write_text(header + code, encoding="utf-8")

    def create(self, name: str, goal: str) -> SkillInfo:
        path = self.path_of(name)
        if path.exists():
            raise OpsError(f"'{name}' 기능이 이미 있어요. 그 기능을 쓰거나, 고쳐 달라고 해 주세요.")
        code = self._generate(f"만들 기능: {goal.strip()}")
        self._write(path, code, goal)
        return self.info(name)

    def fix(self, name: str, problem: str = "") -> SkillInfo:
        """기존 코드 + 요청 + 최근 실행 오류로 다시 작성. 바뀐 코드는 다시 승인을 받아야 실행된다."""
        old = self.info(name)
        last_error = self._registry().get(name, {}).get("last_error", "")
        request = (f"아래 기능을 고쳐 줘. 설명(DESCRIPTION)도 고친 내용에 맞게 쓴다.\n"
                   f"고칠 점: {problem.strip() or '최근 실행 오류를 해결'}\n"
                   + (f"최근 실행 오류: {last_error}\n" if last_error else "")
                   + f"기존 코드:\n```python\n{old.code}```")
        code = self._generate(request)
        self._backup(old.path)
        self._write(old.path, code, f"고침: {problem.strip() or last_error or '오류 수정'}")
        with self._lock:
            data = self._registry()
            data.get(name, {}).pop("last_error", None)
            self._save_registry(data)
        return self.info(name)

    def delete(self, name: str) -> str:
        """삭제 대신 skills/_trash/ 로 옮기고 승인 기록을 지운다 (복원 가능)."""
        info = self.info(name)
        dest = self._backup(info.path, move=True)
        with self._lock:
            data = self._registry()
            data.pop(name, None)
            self._save_registry(data)
        return f"'{name}' 기능을 지웠어요. (복원하려면 skills/_trash/{dest.name} 을 skills 폴더로 옮기면 돼요)"

    def _backup(self, path: Path, move: bool = False) -> Path:
        trash = self.folder / "_trash"
        trash.mkdir(parents=True, exist_ok=True)
        dest = trash / f"{path.stem}.{datetime.now(KST):%Y%m%d-%H%M%S}.py"
        if move:
            os.replace(path, dest)
        else:
            dest.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        return dest

    def _record_error(self, name: str, error: str) -> None:
        with self._lock:
            data = self._registry()
            data.setdefault(name, {})["last_error"] = error[:500]
            self._save_registry(data)

    # --- 실행 ---
    def run(self, name: str, user_input: str = "", timeout: int = RUN_TIMEOUT) -> str:
        info = self.info(name)
        payload = json.dumps({"input": user_input, "folders": self.folders}, ensure_ascii=False)
        try:
            proc = subprocess.run(
                [self.python, "-I", str(RUNNER), str(info.path)],
                input=payload.encode("utf-8"), capture_output=True, timeout=timeout,
                cwd=str(self.folder), creationflags=CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as e:
            self._record_error(name, f"{timeout}초 시간 초과")
            raise OpsError(f"'{name}' 기능이 {timeout}초 안에 끝나지 않아서 중단했어요.") from e
        out = proc.stdout.decode("utf-8", errors="replace").strip().splitlines()
        try:
            result = json.loads(out[-1]) if out else {}
        except ValueError:
            result = {}
        if not result:
            err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
            self._record_error(name, err[-1] if err else "결과 없음")
            raise OpsError(f"'{name}' 기능 실행 실패: {err[-1] if err else '결과 없음'} (\"고쳐줘\"라고 하면 다시 만들어요)")
        if not result.get("ok"):
            self._record_error(name, f"{result.get('error')}\n{result.get('trace', '')}")
            raise OpsError(f"'{name}' 기능 실행 중 오류: {result.get('error')} (\"고쳐줘\"라고 하면 다시 만들어요)")
        return str(result.get("result"))
