"""타이머·알람.

- "10분", "1시간 30분", "30초", "90" (분으로 간주) 같은 길이
- "07:30", "7시 반", "오후 3시 10분" 같은 시각 (이미 지났으면 다음 날)
아르젠이 켜져 있는 동안만 동작한다 (껐다 켜면 사라짐).
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from ..memory.store import KST
from .system_ops import OpsError

MAX_DURATION = timedelta(hours=24)
MAX_TIMERS = 20
_UNITS = {"시간": 3600, "h": 3600, "분": 60, "m": 60, "초": 1, "s": 1}


def parse_duration(text: str) -> timedelta:
    t = text.strip().lower().replace(" ", "")
    if re.fullmatch(r"\d+", t):
        return timedelta(minutes=int(t))  # 숫자만 있으면 분
    t = t.replace("반", "30분") if re.search(r"시간반", t) else t
    total = 0
    pos = 0
    for m in re.finditer(r"(\d+)(시간|분|초|h|m|s)", t):
        if m.start() != pos:
            break
        total += int(m.group(1)) * _UNITS[m.group(2)]
        pos = m.end()
    t_rest = t[pos:].removesuffix("뒤").removesuffix("후").removesuffix("있다가")
    if total == 0 or t_rest:
        raise OpsError(f"'{text}'을(를) 시간 길이로 이해하지 못했어요. (예: 10분, 1시간 30분)")
    return timedelta(seconds=total)


def parse_clock(text: str, now: datetime) -> datetime:
    """시각 → 다음에 오는 그 시각. 오전/오후가 없고 12시 이하면 가장 가까운 미래로 잡는다."""
    t = text.strip().replace(" ", "")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", t)
    pm = am = False
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        am, pm = t.startswith(("오전", "아침", "새벽")), t.startswith(("오후", "저녁", "밤"))
        m = re.fullmatch(r"(?:오전|오후|아침|저녁|밤|새벽)?(\d{1,2})시(?:(\d{1,2})분|(반))?", t)
        if not m:
            raise OpsError(f"'{text}'을(를) 시각으로 이해하지 못했어요. (예: 07:30, 7시 반)")
        hour = int(m.group(1))
        minute = 30 if m.group(3) else int(m.group(2) or 0)
        if pm and hour < 12:
            hour += 12
        if am and hour == 12:
            hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise OpsError(f"'{text}'은(는) 올바른 시각이 아니에요.")
    candidates = [now.replace(hour=hour, minute=minute, second=0, microsecond=0)]
    if not (am or pm) and hour <= 12 and not re.fullmatch(r"\d{2}:\d{2}", t):
        # "7시"처럼 오전/오후가 없으면 7시와 19시 중 가까운 미래
        candidates.append(candidates[0].replace(hour=(hour + 12) % 24))
    future = []
    for c in candidates:
        while c <= now:
            c += timedelta(days=1)
        future.append(c)
    return min(future)


def describe_time(target: datetime, now: datetime) -> str:
    day = "오늘" if target.date() == now.date() else "내일" if target.date() == (now + timedelta(days=1)).date() else target.strftime("%m월 %d일")
    ampm = "오전" if target.hour < 12 else "오후"
    hour12 = target.hour % 12 or 12
    minute = f" {target.minute}분" if target.minute else ""
    return f"{day} {ampm} {hour12}시{minute}"


def describe_left(delta: timedelta) -> str:
    secs = max(0, int(delta.total_seconds()))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{h}시간" if h else "", f"{m}분" if m else "", f"{s}초" if s and not h else ""]
    return " ".join(p for p in parts if p) or "곧"


@dataclass
class TimerEntry:
    id: int
    target: datetime
    message: str
    handle: object  # threading.Timer (테스트에서는 가짜)


class TimerManager:
    def __init__(
        self,
        on_alert: Callable[[str], None],
        clock: Callable[[], datetime] = lambda: datetime.now(KST),
        start_timer: Callable[[float, Callable[[], None]], object] | None = None,
    ) -> None:
        self.on_alert = on_alert
        self.clock = clock
        self._start_timer = start_timer or self._thread_timer
        self._timers: dict[int, TimerEntry] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    @staticmethod
    def _thread_timer(seconds: float, fn: Callable[[], None]):
        t = threading.Timer(seconds, fn)
        t.daemon = True
        t.start()
        return t

    def add(self, duration: str | None, at: str | None, message: str | None) -> str:
        now = self.clock()
        if duration and at:
            raise OpsError("'얼마 뒤'와 '몇 시' 중 하나만 정해 주세요.")
        if duration:
            target = now + parse_duration(duration)
        elif at:
            target = parse_clock(at, now)
        else:
            raise OpsError("언제 알려 드릴지 정해 주세요. (예: 10분 뒤, 7시 반)")
        if target - now > MAX_DURATION:
            raise OpsError("타이머는 24시간 이내로만 정할 수 있어요.")
        message = (message or "").strip() or "타이머가 끝났어요."
        with self._lock:
            if len(self._timers) >= MAX_TIMERS:
                raise OpsError(f"타이머는 최대 {MAX_TIMERS}개까지예요.")
            tid = self._next_id
            self._next_id += 1
            handle = self._start_timer((target - now).total_seconds(), lambda: self._fire(tid))
            self._timers[tid] = TimerEntry(tid, target, message, handle)
        return (f"{tid}번 타이머: {describe_time(target, now)}에 알려 드릴게요 "
                f"({describe_left(target - now)} 뒤). 내용: {message}")

    def _fire(self, tid: int) -> None:
        with self._lock:
            entry = self._timers.pop(tid, None)
        if entry:
            self.on_alert(f"⏰ {entry.message}")

    def list(self) -> str:
        now = self.clock()
        with self._lock:
            entries = sorted(self._timers.values(), key=lambda e: e.target)
        if not entries:
            return "설정된 타이머가 없어요."
        lines = [f"타이머 {len(entries)}개"]
        lines += [f"  {e.id}번: {describe_time(e.target, now)} ({describe_left(e.target - now)} 남음) - {e.message}"
                  for e in entries]
        return "\n".join(lines)

    def upcoming(self) -> list[TimerEntry]:
        """남은 타이머 (울릴 시각 순)."""
        with self._lock:
            return sorted(self._timers.values(), key=lambda e: e.target)

    def cancel(self, tid: str | None) -> str:
        with self._lock:
            if tid:
                num = re.sub(r"\D", "", tid)
                entry = self._timers.pop(int(num), None) if num else None
                if not entry:
                    raise OpsError(f"{tid}번 타이머가 없어요.")
                targets = [entry]
            else:
                targets = list(self._timers.values())
                self._timers.clear()
        for e in targets:
            cancel = getattr(e.handle, "cancel", None)
            if cancel:
                cancel()
        if not targets:
            return "취소할 타이머가 없어요."
        return f"타이머 {len(targets)}개를 취소했어요."
