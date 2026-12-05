"""루틴: 여러 작업을 이름 하나로 묶어 저장한다. (예: 게임 모드 = 디코 켜기 + 롤 켜기 + 볼륨 올리기)

- data/routines.json 에 저장 (임시 파일에 쓴 뒤 바꿔치기)
- 루틴 안에 루틴을 넣거나, 루틴이 새 기능(skill.create)을 만들게 하는 것은 금지
- 실행할 때는 저장된 단계를 펼쳐서 일반 작업과 똑같이 승인 규칙을 적용한다
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

from ..core.planner import Action, validate
from ..memory.store import KST
from .apps import normalize
from .system_ops import OpsError

MAX_STEPS = 10
MAX_ROUTINES = 50
FORBIDDEN = {"routine.save", "routine.run", "routine.list", "routine.delete",
             "skill.create", "skill.fix", "skill.delete", "arzen.exit"}


class RoutineStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self._data: dict[str, dict] = {}
        self.load_warning: str | None = None
        if self.path and self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                self.load_warning = f"루틴 파일을 읽지 못해서 빈 목록으로 시작해요: {e}"
                self._data = {}

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _key(self, name: str) -> str:
        key = normalize(name).removesuffix("루틴")
        if not key:
            raise OpsError("루틴 이름이 비어 있어요.")
        return key

    # --- 조회 ---
    def names(self) -> list[str]:
        with self._lock:
            return [v["name"] for v in self._data.values()]

    def get(self, name: str) -> list[Action]:
        with self._lock:
            entry = self._data.get(self._key(name))
        if not entry:
            raise OpsError(f"'{name}' 루틴이 없어요.")
        plan = validate({"type": "action", "actions": entry["steps"]})
        if plan.kind != "action":  # 도구 목록이 바뀌어서 더는 유효하지 않은 단계가 있음
            raise OpsError(f"'{entry['name']}' 루틴에 지금은 쓸 수 없는 단계가 있어요: {plan.errors}")
        return plan.actions

    def describe(self, name: str) -> list[str]:
        return [_step_text(a) for a in self.get(name)]

    def describe_all(self) -> str:
        names = self.names()
        if not names:
            return "저장된 루틴이 없어요."
        lines = [f"루틴 {len(names)}개"]
        for n in names:
            try:
                lines.append(f"  {n}: " + " → ".join(self.describe(n)))
            except OpsError as e:
                lines.append(f"  {n}: (사용 불가) {e}")
        return "\n".join(lines)

    # --- 변경 ---
    def save(self, name: str, actions: list[Action]) -> str:
        name = " ".join(name.split()).removesuffix(" 루틴").removesuffix("루틴").strip()
        key = self._key(name)
        if not actions:
            raise OpsError("루틴에 넣을 작업이 없어요.")
        if len(actions) > MAX_STEPS:
            raise OpsError(f"루틴은 최대 {MAX_STEPS}단계까지예요.")
        bad = [a.tool for a in actions if a.tool in FORBIDDEN]
        if bad:
            raise OpsError(f"루틴에 넣을 수 없는 작업이에요: {', '.join(bad)}")
        with self._lock:
            if key not in self._data and len(self._data) >= MAX_ROUTINES:
                raise OpsError(f"루틴은 최대 {MAX_ROUTINES}개까지예요.")
            existed = key in self._data
            self._data[key] = {
                "name": name,
                "steps": [{"tool": a.tool, "args": a.args} for a in actions],
                "saved": datetime.now(KST).isoformat(timespec="seconds"),
            }
            self._save()
        steps = "\n".join(f"  {i}. {_step_text(a)}" for i, a in enumerate(actions, 1))
        return f"'{name}' 루틴을 {'수정' if existed else '저장'}했어요.\n{steps}"

    def delete(self, name: str) -> str:
        with self._lock:
            entry = self._data.pop(self._key(name), None)
            if not entry:
                raise OpsError(f"'{name}' 루틴이 없어요.")
            self._save()
        return f"'{entry['name']}' 루틴을 지웠어요."


def _step_text(a: Action) -> str:
    args = ", ".join(f"{k}={v}" for k, v in a.args.items())
    return f"{a.spec.title}" + (f" ({args})" if args else "")
