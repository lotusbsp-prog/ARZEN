"""할 일 목록. data/todos.json 에 저장해서 아르젠을 껐다 켜도 남는다.

저장은 임시 파일에 쓴 뒤 바꿔치기(os.replace)해서, 저장 도중 꺼져도 파일이 깨지지 않게 한다.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from ..memory.store import KST
from .system_ops import OpsError

MAX_ITEMS = 200
MAX_TEXT = 200


@dataclass
class TodoItem:
    id: int
    text: str
    done: bool
    created: str

    def line(self) -> str:
        mark = "✔" if self.done else "□"
        return f"{mark} {self.id}. {self.text}"


class TodoStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None  # None이면 메모리에만 보관 (테스트용)
        self._lock = threading.RLock()
        self.items: list[TodoItem] = []
        self.next_id = 1
        self.load_warning: str | None = None
        self._load()

    # --- 저장 ---
    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.items = [TodoItem(**i) for i in data.get("items", [])]
            self.next_id = max([int(data.get("next_id", 1))] + [i.id + 1 for i in self.items])
        except (OSError, ValueError, TypeError) as e:
            # 깨진 파일은 지우지 않고 따로 보관한 뒤 빈 목록으로 시작한다
            stamp = datetime.now(KST).strftime("%Y%m%d-%H%M%S")
            backup = self.path.with_name(f"todos.broken-{stamp}.json")
            try:
                os.replace(self.path, backup)
                where = f"{backup.name}로 보관했어요"
            except OSError:
                where = "원본은 그대로 두었어요"
            self.items, self.next_id = [], 1
            self.load_warning = f"할 일 파일이 손상돼서 빈 목록으로 시작해요 ({where}): {e}"

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"next_id": self.next_id, "items": [asdict(i) for i in self.items]}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # --- 기능 ---
    def add(self, text: str) -> str:
        text = " ".join(text.split())[:MAX_TEXT]
        if not text:
            raise OpsError("할 일 내용이 비어 있어요.")
        with self._lock:
            if len(self.items) >= MAX_ITEMS:
                raise OpsError(f"할 일은 최대 {MAX_ITEMS}개까지예요. 완료한 것을 지워 주세요.")
            item = TodoItem(self.next_id, text, False, datetime.now(KST).isoformat(timespec="seconds"))
            self.items.append(item)
            self.next_id += 1
            self._save()
        return f"할 일 {item.id}번에 추가했어요: {text}"

    def list(self) -> str:
        with self._lock:
            items = list(self.items)
        if not items:
            return "할 일이 없어요."
        todo = [i for i in items if not i.done]
        done = [i for i in items if i.done]
        lines = [f"할 일 {len(todo)}개" + (f" (완료 {len(done)}개)" if done else "")]
        lines += [f"  {i.line()}" for i in todo + done]
        return "\n".join(lines)

    def pending(self) -> list[TodoItem]:
        """아직 안 한 할 일 (번호 순)."""
        with self._lock:
            return [i for i in self.items if not i.done]

    def mark_done(self, id_text: str) -> str:
        with self._lock:
            targets = self._select(id_text, allow_groups=False)
            for i in targets:
                i.done = True
            self._save()
        return "완료로 표시했어요: " + ", ".join(f"{i.id}. {i.text}" for i in targets)

    def select_for_delete(self, id_text: str) -> list[TodoItem]:
        with self._lock:
            return [TodoItem(**asdict(i)) for i in self._select(id_text, allow_groups=True)]

    def delete(self, ids: list[int]) -> str:
        with self._lock:
            before = len(self.items)
            self.items = [i for i in self.items if i.id not in set(ids)]
            removed = before - len(self.items)
            self._save()
        return f"할 일 {removed}개를 지웠어요."

    # --- 보조 ---
    def _select(self, id_text: str, allow_groups: bool) -> list[TodoItem]:
        t = id_text.strip().lower()
        if allow_groups and t in ("done", "완료", "완료한것", "끝난것"):
            targets = [i for i in self.items if i.done]
            if not targets:
                raise OpsError("완료한 할 일이 없어요.")
            return targets
        if allow_groups and t in ("all", "전부", "모두", "다"):
            if not self.items:
                raise OpsError("할 일이 없어요.")
            return list(self.items)
        nums = [int(n) for n in re.findall(r"\d+", t)]
        if not nums:
            raise OpsError(f"할 일 번호를 알려 주세요. ('{id_text}')")
        by_id = {i.id: i for i in self.items}
        missing = [n for n in nums if n not in by_id]
        if missing:
            raise OpsError(f"없는 할 일 번호예요: {', '.join(map(str, missing))}")
        return [by_id[n] for n in dict.fromkeys(nums)]
