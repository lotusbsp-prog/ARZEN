"""ACTION ENGINE: 검증·승인된 작업을 실제로 수행한다.

LLM은 여기에 직접 접근하지 않는다. main → SECURITY(authorize) → ACTION ENGINE 순서로만 호출된다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..core.planner import Action, Plan
from ..memory.store import KST
from ..security import SecurityError, authorize, check_terminate_target
from .apps import AppEntry, AppRegistry, normalize
from .files import FileManager
from .system_ops import OpsError, SystemOps
from .timers import TimerManager, describe_time
from .routines import RoutineStore
from .todos import TodoStore

# 승인 전에 실제 대상을 확정해야 하는 작업
RESOLVED_TOOLS = {"file.open", "file.move", "file.delete", "todo.delete", "skill.run", "skill.delete",
                  "routine.delete", "memory.forget"}
FORGET_LIMIT = 30  # 한 번에 지울 수 있는 기억 수
MAX_PLAN_ACTIONS = 15  # 루틴을 펼친 뒤 한 번에 실행할 최대 작업 수
CLIPBOARD_MAX_CHARS = 3000  # 엔진 문맥(8192토큰)을 넘지 않게
BRIEF_MAX_TODOS = 5

_STAT_ITEMS = {
    "battery": "battery", "배터리": "battery", "전원": "battery",
    "cpu": "cpu", "씨피유": "cpu", "프로세서": "cpu",
    "ram": "ram", "램": "ram", "메모리": "ram", "memory": "ram",
    "disk": "disk", "디스크": "disk", "용량": "disk", "저장공간": "disk", "ssd": "disk", "하드": "disk",
    "gpu": "gpu", "그래픽": "gpu", "그래픽카드": "gpu", "vram": "gpu",
}


def _gb(n: int) -> str:
    return f"{n / 1024 ** 3:.1f}GB"


def format_stats(stats: dict, item: str = "") -> str:
    """system_stats 결과를 한국어로. item이 있으면 그 항목만 (없는 항목이면 전부)."""
    key = _STAT_ITEMS.get(item.strip().lower().replace(" ", ""), "")
    lines: list[str] = []
    want = lambda k: not key or key == k  # noqa: E731
    p = stats.get("power")
    if want("battery"):
        if p is None or p.no_battery:
            lines.append("배터리: 없음 (데스크톱이거나 확인할 수 없어요)")
        else:
            pct = f"{p.percent}%" if p.percent is not None else "잔량 모름"
            plug = {True: "충전기 연결됨", False: "배터리 사용 중"}.get(p.on_ac, "")
            saver = ", 절전 모드" if p.saver else ""
            lines.append(f"배터리: {pct} ({plug}{saver})" if plug else f"배터리: {pct}{saver}")
    if want("cpu") and "cpu" in stats:
        lines.append(f"CPU 사용률: {stats['cpu']:.0f}%")
    if want("ram") and "mem_total" in stats:
        used, total = stats["mem_used"], stats["mem_total"]
        lines.append(f"메모리: {_gb(used)} / {_gb(total)} 사용 ({used / total * 100:.0f}%)")
    if want("disk") and stats.get("disks"):
        for drive, free, total in stats["disks"]:
            lines.append(f"{drive} 드라이브: {_gb(free)} 남음 (전체 {_gb(total)})")
    if want("gpu"):
        for name, used, total, util in stats.get("gpus") or []:
            lines.append(f"그래픽카드 {name}: 사용률 {util}%, VRAM {used / 1024:.1f} / {total / 1024:.1f}GB")
        if key == "gpu" and not stats.get("gpus"):
            lines.append("그래픽카드: NVIDIA 그래픽카드를 찾지 못했어요 (내장 그래픽은 확인 못 해요)")
    return "\n".join(lines) if lines else "확인할 수 있는 정보가 없어요."

WEEKDAYS = "월화수목금토일"
_SAFE_IMAGE = re.compile(r"^[A-Za-z0-9 ._\-]{1,60}$")
_SKIP_SHORTCUT = ("uninstall", "제거", "readme", "help", "도움말")


@dataclass
class ActionResult:
    action: Action
    ok: bool
    message: str


@dataclass
class RunReport:
    results: list[ActionResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results)

    def describe(self) -> str:
        return "\n".join(("✔ " if r.ok else "✘ ") + r.message for r in self.results)


class ActionEngine:
    def __init__(
        self, ops: SystemOps, log_path: str | Path | None = None, apps: AppRegistry | None = None,
        on_alert=None,
        todo_path: str | Path | None = None,
        skills=None,
        routine_path: str | Path | None = None,
        memory=None,
    ) -> None:
        self.ops = ops
        self.apps = apps or AppRegistry()
        self.log_path = Path(log_path) if log_path else None
        self.launched: list[str] = []  # 이번 세션에 실행한 앱 (최근 순서 추적용)
        self._shortcut_cache: list[Path] | None = None
        self.files = FileManager(ops)
        self._on_alert = on_alert or (lambda msg: print(f"\n[알림] {msg}"))
        self.timers = TimerManager(on_alert=self._alert)
        self.todos = TodoStore(todo_path)
        self.skills = skills  # SkillManager (None이면 스킬 기능 꺼짐)
        self.routines = RoutineStore(routine_path)
        self.memory = memory  # MemoryManager (기억 지우기용, None이면 꺼짐)

    # --- 진입점 ---
    def prepare(self, plan: Plan) -> None:
        """승인 전에 파일 작업의 실제 대상을 확정해서 plan.resolved에 넣는다.
        대상을 확정할 수 없으면 OpsError (승인 요청 자체를 하지 않음)."""
        plan.resolved = {}
        expanded: list[Action] = []
        for action in plan.actions:
            if action.tool == "routine.run":
                # 루틴은 저장된 단계로 펼친다 → 각 단계의 위험 등급대로 승인 규칙이 적용됨
                expanded += self.routines.get(action.args["name"])
            elif action.tool in ("skill.create", "skill.fix"):
                # 기능 코드를 새로 만들거나 고쳐서 저장한 뒤, '승인 전 스킬 실행' 작업으로 바꾼다
                if action.tool == "skill.create" and self._skills().exists(action.args["name"]):
                    # 분류기가 이미 있는 기능을 또 만들려고 하면 새로 만들지 않고 기존 기능을 쓴다
                    info = self._skills().info(action.args["name"])
                elif action.tool == "skill.create":
                    info = self._skills().create(action.args["name"], action.args["goal"])
                else:
                    info = self._skills().fix(action.args["name"], action.args.get("problem", ""))
                run_args = {"name": info.name}
                if action.args.get("input"):
                    run_args["input"] = action.args["input"]
                expanded.append(Action("skill.run", run_args))
            else:
                expanded.append(action)
        if len(expanded) > MAX_PLAN_ACTIONS:
            raise OpsError(f"한 번에 실행할 작업이 너무 많아요 ({len(expanded)}개, 최대 {MAX_PLAN_ACTIONS}개).")
        plan.actions = expanded
        for i, action in enumerate(plan.actions):
            if action.tool in RESOLVED_TOOLS:
                plan.resolved[i] = self._resolve(action)

    def run(self, plan: Plan, approved_fp: str | None) -> RunReport:
        authorize(plan, approved_fp)  # 승인한 계획(확정 대상 포함)과 다르면 여기서 중단
        report = RunReport()
        for i, action in enumerate(plan.actions):
            try:
                resolved = None
                if action.tool in RESOLVED_TOOLS:
                    resolved = self._resolve(action)
                    if resolved != plan.resolved.get(i):
                        raise SecurityError(
                            f"{action.spec.title}: 승인한 뒤 대상이 바뀌어서 실행하지 않았어요. 다시 요청해 주세요.")
                msg = self._dispatch(action, resolved)
                result = ActionResult(action, True, msg)
            except SecurityError as e:
                result = ActionResult(action, False, str(e))
            except OpsError as e:
                result = ActionResult(action, False, f"{action.spec.title} 실패: {e}")
            report.results.append(result)
            self._log(result)
        return report

    # --- 작업별 처리 ---
    def _dispatch(self, action: Action, resolved: dict | None = None) -> str:
        if action.tool in RESOLVED_TOOLS:
            handler = {"file.open": self._file_open, "file.move": self._file_move,
                       "file.delete": self._file_delete,
                       "todo.delete": lambda r: self.todos.delete(r["ids"]),
                       "skill.run": lambda r: self._skill_run(action, r),
                       "skill.delete": lambda r: self._skills().delete(action.args["name"]),
                       "routine.delete": lambda r: self.routines.delete(action.args["name"]),
                       "memory.forget": self._forget}[action.tool]
            return handler(resolved)
        handler = {
            "app.launch": self._launch,
            "app.terminate": self._terminate,
            "web.open": self._open_url,
            "process.list": self._process_list,
            "system.volume": self._volume,
            "media.control": self._media,
            "todo.add": lambda a: self.todos.add(a["text"]),
            "todo.list": lambda a: self.todos.list(),
            "todo.done": lambda a: self.todos.mark_done(a["id"]),
            "skill.list": lambda a: self._skills().describe_all(),
            "routine.list": lambda a: self.routines.describe_all(),
            "timer.set": lambda a: self.timers.add(a.get("duration"), a.get("at"), a.get("message")),
            "timer.list": lambda a: self.timers.list(),
            "timer.cancel": lambda a: self.timers.cancel(a.get("id")),
            "system.time": self._time,
            "system.briefing": lambda a: self.briefing(),
            "system.info": lambda a: format_stats(self.ops.system_stats(), a.get("item", "")),
            "clipboard.read": self._clipboard_read,
            "clipboard.write": self._clipboard_write,
            "file.list": lambda a: self.files.list_folder(a["folder"]),
            "file.search": lambda a: self.files.search(a["query"], a.get("folder")),
        }.get(action.tool)
        if handler is None:
            raise OpsError(f"구현되지 않은 작업: {action.tool}")
        return handler(action.args)

    # --- 기억 ---
    def _forget(self, r: dict) -> str:
        removed, cleared = self.memory.store.forget(r["messages"], r["summaries"])
        return f"기억을 지웠어요. (대화 {removed}건 삭제, 요약 {cleared}건 비움)"

    # --- 스킬 ---
    def _skills(self):
        if self.skills is None:
            raise OpsError("스킬 기능이 꺼져 있어요. (config.json의 skills_enabled)")
        return self.skills

    def _skill_run(self, action: Action, r: dict) -> str:
        name = action.args["name"]
        if r.get("needs_approval"):
            self._skills().approve(name, r["sha"])  # 여기까지 왔다면 사용자가 이 코드(해시)를 승인한 것
        return self._skills().run(name, action.args.get("input", ""))

    # --- 볼륨·알림 ---
    def _volume(self, args: dict[str, str]) -> str:
        action = args["action"].strip().lower()
        action = {"올려": "up", "올리기": "up", "내려": "down", "내리기": "down",
                  "음소거": "mute", "꺼": "mute", "켜": "mute"}.get(action, action)
        if action not in ("up", "down", "mute"):
            raise OpsError(f"볼륨 동작을 이해하지 못했어요: {args['action']}")
        if action == "mute":
            self.ops.volume_key("mute", 1)
            return "음소거를 전환했어요."
        digits = "".join(c for c in args.get("amount", "") if c.isdigit())
        amount = min(int(digits), 100) if digits else 10
        presses = max(1, round(amount / 2))  # Windows 볼륨 키 한 번 = 약 2%
        self.ops.volume_key(action, presses)
        return f"볼륨을 약 {presses * 2}% {'올렸어요' if action == 'up' else '내렸어요'}."

    def _media(self, args: dict[str, str]) -> str:
        action = args["action"].strip().lower()
        action = {"play": "play_pause", "pause": "play_pause", "재생": "play_pause", "멈춤": "play_pause",
                  "다음": "next", "이전": "prev", "previous": "prev"}.get(action, action)
        names = {"play_pause": "재생/일시정지", "next": "다음 곡", "prev": "이전 곡"}
        if action not in names:
            raise OpsError(f"미디어 동작을 이해하지 못했어요: {args['action']}")
        self.ops.media_key(action)
        return f"{names[action]} 신호를 보냈어요."

    def _alert(self, message: str) -> None:
        self.ops.beep()
        self._on_alert(message)
        self._log(ActionResult(Action("timer.set", {}), True, f"알림: {message}"))

    # --- 파일 작업 ---
    def _resolve(self, action: Action) -> dict:
        a = action.args
        if action.tool == "memory.forget":
            if self.memory is None:
                raise OpsError("기억 기능이 꺼져 있어요.")
            hits = self.memory.store.search(a["query"], limit=FORGET_LIMIT, exclude_session=self.memory.session_id)
            if not hits:
                raise OpsError(f"'{a['query']}'에 해당하는 기억이 없어요.")
            return {"files": [f"({h.date} {h.kind}) {h.text[:60]}".replace("\n", " / ") for h in hits],
                    "messages": sorted(h.ref[1] for h in hits if h.ref[0] == "message"),
                    "summaries": sorted(h.ref[1] for h in hits if h.ref[0] == "summary")}
        if action.tool == "routine.delete":
            steps = self.routines.describe(a["name"])
            return {"files": [f"{a['name']}: " + " → ".join(steps)], "steps": steps}
        if action.tool == "skill.delete":
            info = self._skills().info(a["name"])
            return {"files": [f"{info.name}: {info.description}", "→ skills/_trash/ 로 옮겨요 (복원 가능)"],
                    "sha": info.sha}
        if action.tool == "skill.run":
            info = self._skills().info(a["name"])
            lines = [f"기능: {info.name} — {info.description}"]
            if not info.approved:
                lines.append("※ 처음 실행하거나 코드가 바뀐 기능이라 승인이 필요해요")
                lines += [f"⚠ {w}" for w in info.warnings] or ["위험해 보이는 코드 없음"]
                lines.append(f"파일: skills/{info.name}.py")
                code = [ln for ln in info.code.splitlines() if ln.strip() and not ln.startswith("# ")]
                lines += [f"│ {ln}" for ln in code]
            return {"files": lines, "sha": info.sha, "needs_approval": not info.approved}
        if action.tool == "todo.delete":
            items = self.todos.select_for_delete(a["id"])
            return {"files": [f"{i.id}. {i.text}" + (" (완료)" if i.done else "") for i in items],
                    "ids": [i.id for i in items]}
        fm = self.files
        if action.tool == "file.open":
            path = fm.find_one(a["folder"], a["name"])
            return {"files": [fm.display(path)], "paths": [str(path)]}
        files = fm.match_files(a["folder"], a["pattern"], a.get("exclude"))
        info = {"files": [fm.display(p) for p in files], "paths": [str(p) for p in files]}
        if action.tool == "file.move":
            dest = fm.resolve_folder(a["dest"])
            if dest == fm.resolve_folder(a["folder"]):
                raise OpsError("옮길 폴더가 원래 폴더와 같아요.")
            info["dest"] = fm.display(dest)
            info["dest_path"] = str(dest)
        return info

    def _file_open(self, r: dict) -> str:
        self.files.open(Path(r["paths"][0]))
        return f"{r['files'][0]} 열었어요."

    def _file_move(self, r: dict) -> str:
        problems = self.files.move([Path(p) for p in r["paths"]], Path(r["dest_path"]))
        moved = len(r["paths"]) - len(problems)
        msg = f"파일 {moved}개를 {r['dest']}(으)로 옮겼어요."
        if problems:
            msg += "\n  " + "\n  ".join(problems)
        return msg

    def _file_delete(self, r: dict) -> str:
        self.files.trash([Path(p) for p in r["paths"]])
        return f"파일 {len(r['paths'])}개를 휴지통으로 보냈어요. (휴지통에서 복원할 수 있어요)"

    def _launch(self, args: dict[str, str]) -> str:
        name = args["name"]
        app = self.apps.find(name)
        errors: list[str] = []
        if app:
            for cand in app.launch:
                try:
                    self.ops.start(cand.target, cand.args)
                    return self._launched(app.title)
                except OpsError as e:
                    errors.append(str(e))
        shortcut = self._find_shortcut(app, name)
        if shortcut:
            self.ops.start(str(shortcut))
            return self._launched(app.title if app else shortcut.stem)
        detail = f" ({errors[-1]})" if errors else ""
        raise OpsError(f"'{name}'을(를) 찾지 못했어요{detail}")

    def _launched(self, title: str) -> str:
        self.launched.append(title)
        return f"{title} 실행했어요."

    def _terminate(self, args: dict[str, str]) -> str:
        name = args["name"]
        app = self.apps.find(name)
        if app:
            images = list(app.processes)
            title = app.title
        elif _SAFE_IMAGE.match(name):
            images = [name if name.lower().endswith(".exe") else f"{name}.exe"]
            title = name
        else:
            raise OpsError(f"'{name}'의 프로세스 이름을 몰라서 종료할 수 없어요")
        if not images:
            raise SecurityError(f"{title}은(는) 종료하지 않도록 설정돼 있어요.")
        check_terminate_target(images)
        killed = [img for img in images if self.ops.kill(img)]
        if not killed:
            return f"{title}은(는) 실행 중이 아니에요."
        return f"{title} 종료했어요."

    def _open_url(self, args: dict[str, str]) -> str:
        url = args["url"]
        if not url.startswith(("https://", "http://")):
            raise SecurityError("http(s) 주소만 열 수 있어요.")
        self.ops.open_url(url)
        return f"{url} 열었어요."

    def _process_list(self, args: dict[str, str]) -> str:
        names = self.ops.list_processes()
        running_full = {n.lower() for n in names}
        apps = [a.title for a in self.apps.all()
                if any(p.lower() in running_full for p in a.processes)]
        total = len(set(names))
        if not apps:
            return f"알려진 앱은 실행 중이 아니에요. (전체 프로세스 {total}종)"
        return f"실행 중인 앱: {', '.join(apps)} (전체 프로세스 {total}종)"

    # --- 클립보드 ---
    def read_clipboard(self) -> str:
        """클립보드 글 (앞뒤 공백 제거, 너무 길면 자름). 비어 있으면 OpsError."""
        text = self.ops.get_clipboard().strip()
        if not text:
            raise OpsError("클립보드에 복사된 글이 없어요. (그림이나 파일은 아직 못 읽어요)")
        if len(text) > CLIPBOARD_MAX_CHARS:
            text = text[:CLIPBOARD_MAX_CHARS] + f"\n…(너무 길어서 앞 {CLIPBOARD_MAX_CHARS}자만 읽었어요)"
        return text

    def _clipboard_read(self, args: dict[str, str]) -> str:
        text = self.read_clipboard()
        preview = text if len(text) <= 300 else text[:300] + "…"
        return f"복사된 글 ({len(text)}자):\n{preview}"

    def _clipboard_write(self, args: dict[str, str]) -> str:
        text = (args.get("text") or "").strip()
        if not text:
            raise OpsError("복사할 글이 없어요.")
        self.ops.set_clipboard(text)
        preview = text if len(text) <= 40 else text[:40] + "…"
        return f"클립보드에 복사했어요: {preview}"

    def briefing(self, now: datetime | None = None) -> str:
        """오늘 브리핑: 날짜·시각, 남은 할 일, 걸어 둔 알람. 엔진(LLM) 없이 만든다."""
        now = now or datetime.now(KST)
        ampm = "오전" if now.hour < 12 else "오후"
        lines = [f"{now.month}월 {now.day}일 ({WEEKDAYS[now.weekday()]}) {ampm} {now.hour % 12 or 12}시 {now.minute}분"]
        todos = self.todos.pending()
        if todos:
            shown = todos[:BRIEF_MAX_TODOS]
            more = f" 외 {len(todos) - len(shown)}개" if len(todos) > len(shown) else ""
            lines.append(f"남은 할 일 {len(todos)}개: " + ", ".join(f"{t.id}. {t.text}" for t in shown) + more)
        else:
            lines.append("남은 할 일은 없어요.")
        timers = self.timers.upcoming()
        if timers:
            first = timers[0]
            lines.append(f"알람 {len(timers)}개 · 다음: {describe_time(first.target, now)} {first.message}")
        if self.todos.load_warning:
            lines.append(f"(할 일 파일 경고: {self.todos.load_warning})")
        return "\n".join(lines)

    def _time(self, args: dict[str, str]) -> str:
        now = datetime.now(KST)
        ampm = "오전" if now.hour < 12 else "오후"
        hour12 = now.hour % 12 or 12
        return (f"지금은 {now.year}년 {now.month}월 {now.day}일 ({WEEKDAYS[now.weekday()]}) "
                f"{ampm} {hour12}시 {now.minute}분이에요.")

    # --- 보조 ---
    def _find_shortcut(self, app: AppEntry | None, name: str) -> Path | None:
        if self._shortcut_cache is None:
            self._shortcut_cache = self.ops.shortcuts()
        wanted = [normalize(n) for n in ((app.shortcut_names + app.aliases) if app else (name,))]
        wanted = [w for w in wanted if w]
        candidates = [p for p in self._shortcut_cache
                      if not any(s in p.stem.lower() for s in _SKIP_SHORTCUT)]
        for w in wanted:  # 1순위: 이름 완전 일치
            for p in candidates:
                if normalize(p.stem) == w:
                    return p
        for w in wanted:  # 2순위: 포함 (2글자 이상)
            if len(w) < 2:
                continue
            for p in candidates:
                if w in normalize(p.stem):
                    return p
        return None

    def _log(self, result: ActionResult) -> None:
        if not self.log_path:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.now(KST).isoformat(timespec="seconds"),
            "tool": result.action.tool, "args": result.action.args,
            "ok": result.ok, "message": result.message,
        }
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
