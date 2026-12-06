"""설치 점검: 어느 PC에서든 저장소를 받은 뒤, 아르젠이 그 PC에서 돌아갈 준비가 됐는지 하나씩 확인한다.

실행: python check.py   (또는 scripts\\check.bat)
결과: ✅ 정상 / ⚠ 동작은 하지만 확인 필요 / ❌ 고쳐야 실행됨
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

OK, WARN, FAIL = "✅", "⚠", "❌"
GB = 1024 ** 3


@dataclass
class Check:
    status: str
    title: str
    detail: str = ""


# ---------------- 개별 점검 ----------------
def check_python() -> list[Check]:
    v = sys.version_info
    out = [Check(OK if v >= (3, 10) else FAIL, "파이썬 버전",
                 f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 10) else " → 3.10 이상 필요"))]
    try:
        import tkinter  # noqa: F401
        out.append(Check(OK, "tkinter (채팅 창)", "사용 가능"))
    except ImportError:
        out.append(Check(WARN, "tkinter (채팅 창)",
                         "없음 → 창 버전 대신 scripts\\run.bat(터미널)만 가능. python.org 설치본에는 기본 포함"))
    return out


def detect_backend(llama_dir: Path) -> str | None:
    """llama.cpp 폴더의 DLL로 빌드 종류를 추정한다."""
    if not llama_dir.is_dir():
        return None
    names = {p.name.lower() for p in llama_dir.iterdir()}
    if any("ggml-cuda" in n for n in names):
        return "CUDA"
    if any("ggml-vulkan" in n for n in names):
        return "Vulkan"
    if any("ggml-sycl" in n for n in names):
        return "SYCL"
    return "CPU"


def check_llama(root: Path, gpu: dict | None) -> list[Check]:
    llama_dir = root / "tools" / "llama.cpp"
    exe = llama_dir / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    if not exe.exists():
        return [Check(FAIL, "llama.cpp", f"{exe} 없음 → SETUP.md 2단계")]
    backend = detect_backend(llama_dir)
    out = [Check(OK, "llama.cpp", f"llama-server 있음 (빌드 종류: {backend})")]
    if gpu and backend != "CUDA":
        out.append(Check(WARN, "llama.cpp 빌드 종류",
                         f"NVIDIA GPU({gpu['name']})가 있는데 {backend} 빌드예요 → CUDA 빌드로 바꾸면 훨씬 빨라요"))
    if backend == "CUDA" and not any("cudart" in p.name.lower() or "cublas" in p.name.lower()
                                     for p in llama_dir.iterdir()):
        out.append(Check(WARN, "CUDA DLL", "cudart/cublas DLL이 안 보여요 → 'CUDA DLLs' zip도 같은 폴더에 풀었는지 확인"))
    return out


def detect_gpu() -> dict | None:
    """NVIDIA GPU 이름과 VRAM(GB). nvidia-smi가 없으면 None."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        name, mem = r.stdout.strip().splitlines()[0].rsplit(",", 1)
        return {"name": name.strip(), "vram_gb": round(int(mem.strip()) / 1024, 1)}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def recommend_model(gpu: dict | None) -> str:
    if gpu and gpu["vram_gb"] >= 10:
        return "Qwen3-8B Q4_K_M (GPU에 전부 올라감)"
    if gpu and gpu["vram_gb"] >= 6:
        return "Qwen3-4B Q4_K_M (8B는 VRAM이 빠듯함)"
    return "Qwen3-4B Q4_K_M (GPU 가속이 약하면 1.7B도 고려)"


def check_gpu(gpu: dict | None) -> list[Check]:
    if not gpu:
        return [Check(WARN, "NVIDIA GPU", "nvidia-smi 없음 → 내장 그래픽/CPU로 동작 (느림). 노트북이면 정상")]
    return [Check(OK, "NVIDIA GPU", f"{gpu['name']}, VRAM {gpu['vram_gb']}GB")]


def check_models(root: Path, model_file: str, gpu: dict | None) -> list[Check]:
    models = root / "models"
    files = sorted(models.glob("*.gguf")) if models.is_dir() else []
    rec = f"추천: {recommend_model(gpu)}"
    if not files:
        return [Check(FAIL, "모델", f"models 폴더에 .gguf 없음 → {rec}")]
    used = (models / model_file) if model_file else files[0]
    lines = ", ".join(f"{p.name}({p.stat().st_size / GB:.1f}GB)" for p in files)
    out = [Check(OK, "모델", f"{lines} / 사용: {used.name} / {rec}")]
    if model_file and not used.exists():
        out.append(Check(FAIL, "모델 설정", f"config.json의 model_file '{model_file}' 파일이 없어요"))
    if gpu and used.exists() and used.stat().st_size / GB > gpu["vram_gb"] * 0.8:
        out.append(Check(WARN, "모델 크기", f"{used.name}이 VRAM의 80%를 넘어요 → 문맥이 길어지면 느려질 수 있어요"))
    return out


def check_config(root: Path) -> tuple[list[Check], dict]:
    path = root / "config.json"
    if not path.exists():
        return [Check(OK, "config.json", "없음 → 기본값 사용")], {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        return [Check(FAIL, "config.json", f"형식 오류: {e}")], {}
    from .config import Settings
    known = set(Settings.__dataclass_fields__)
    unknown = [k for k in data if k not in known]
    if unknown:
        return [Check(WARN, "config.json", f"모르는 설정(무시됨): {', '.join(unknown)}")], data
    return [Check(OK, "config.json", ", ".join(f"{k}={v}" for k, v in data.items()) or "비어 있음")], data


def check_folders(known: dict[str, Path]) -> list[Check]:
    if not known:
        return [Check(WARN, "사용자 폴더", "Windows가 아니라서 확인하지 못했어요 (파일·프로그램 기능은 Windows 전용)")]
    out = []
    names = {"desktop": "바탕화면", "documents": "문서", "downloads": "다운로드"}
    for key, title in names.items():
        p = known.get(key)
        if not p or not Path(p).is_dir():
            out.append(Check(FAIL, f"{title} 폴더", f"찾을 수 없음: {p}"))
            continue
        onedrive = "onedrive" in str(p).lower()
        out.append(Check(OK, f"{title} 폴더", f"{p}" + (" (OneDrive)" if onedrive else "")))
    return out


def check_skills(folder: Path, has_onedrive: bool) -> list[Check]:
    if not folder.is_dir():
        return [Check(OK, "만든 기능(skills)", "아직 없음")]
    from .skills.manager import inspect_code
    out = []
    for p in sorted(folder.glob("*.py")):
        try:
            _, warnings = inspect_code(p.read_text(encoding="utf-8"))
        except Exception as e:  # 형식이 깨진 파일
            out.append(Check(WARN, f"기능 {p.stem}", f"읽을 수 없음: {e}"))
            continue
        path_warn = [w for w in warnings if "경로" in w]
        if path_warn:
            level = WARN if has_onedrive else OK
            note = "OneDrive PC라 다른 위치에 저장될 수 있어요 → '고쳐줘'로 다시 만들기 추천" if has_onedrive else "이 PC에서는 괜찮음"
            out.append(Check(level, f"기능 {p.stem}", f"경로를 직접 추측함 · {note}"))
        else:
            out.append(Check(OK, f"기능 {p.stem}", "문제 없음"))
    return out or [Check(OK, "만든 기능(skills)", "아직 없음")]


def _writable(folder: Path) -> str | None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        return str(e)
    return None


def check_data(root: Path, data_dir: str) -> tuple[list[Check], object]:
    from .shared import resolve_paths
    try:
        paths = resolve_paths(root, data_dir)
    except ValueError as e:
        return [Check(FAIL, "데이터 위치", str(e))], None
    out = []
    if paths.shared:
        existed = paths.data.exists()
        err = _writable(paths.data)
        if err:
            out.append(Check(FAIL, "데이터 위치(공유)", f"{paths.data} 쓰기 불가: {err}"))
        else:
            have = [n for n in ("arzen.db", "todos.json", "routines.json") if (paths.data / n).exists()]
            note = f"공유 중인 데이터: {', '.join(have)}" if have else "아직 비어 있음 (처음 실행 때 이 PC 데이터를 복사)"
            out.append(Check(OK, "데이터 위치(공유)", f"{paths.data} · {note}" + ("" if existed else " · 폴더를 새로 만들었어요")))
    else:
        err = _writable(paths.data)
        out.append(Check(FAIL if err else OK, "데이터 위치",
                         f"쓰기 불가: {err}" if err else f"{paths.data} (이 PC에만 저장. 여러 PC 공유는 SETUP.md 참고)"))
    return out, paths


def check_server(url: str) -> list[Check]:
    from .llm import LlamaServerBackend
    if LlamaServerBackend(url).health_check():
        return [Check(OK, "엔진 연결", f"{url} 응답함")]
    return [Check(OK, "엔진 연결", f"{url} 꺼져 있음 (창 버전은 자동으로 켬)")]


# ---------------- 전체 ----------------
def run_checks(root: Path, known_folders: dict[str, Path] | None = None,
               gpu: dict | None | str = "detect", server: bool = True) -> list[Check]:
    if gpu == "detect":
        gpu = detect_gpu()
    checks: list[Check] = []
    checks += check_python()
    config_checks, data = check_config(root)
    checks += config_checks
    checks += check_gpu(gpu)
    checks += check_llama(root, gpu)
    checks += check_models(root, data.get("model_file", ""), gpu)
    if known_folders is None:
        try:
            from .actions import default_ops
            known_folders = default_ops().known_folders()
        except Exception:
            known_folders = {}
    checks += check_folders(known_folders)
    has_onedrive = any("onedrive" in str(p).lower() for p in known_folders.values())
    data_checks, paths = check_data(root, data.get("data_dir", "data"))
    checks += data_checks
    checks += check_skills(paths.skills if paths else root / "skills", has_onedrive)
    if server:
        checks += check_server(data.get("server_url", "http://127.0.0.1:8080"))
    return checks


def report(checks: list[Check]) -> str:
    width = max(len(c.title) for c in checks) + 2
    lines = [f"{c.status} {c.title.ljust(width)}{c.detail}" for c in checks]
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    if fails:
        summary = f"❌ 고쳐야 할 항목 {fails}개, 확인할 항목 {warns}개"
    elif warns:
        summary = f"⚠ 실행은 되지만 확인할 항목 {warns}개"
    else:
        summary = "✅ 모두 정상. scripts\\arzen.bat 으로 시작하세요."
    return "\n".join(["아르젠 설치 점검", "-" * 40, *lines, "-" * 40, summary])
