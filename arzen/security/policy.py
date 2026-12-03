"""SECURITY: 실행 전 승인과 승인 대상 고정.

원칙
- 읽기 작업은 바로 실행, 변경/위험 작업은 사용자 승인 후 실행
- 승인한 계획과 실행하려는 계획이 다르면 실행하지 않는다 (지문 비교)
- 승인은 일정 시간이 지나면 만료된다
- 시스템 핵심 프로세스는 승인과 상관없이 종료하지 않는다
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from enum import Enum

from ..core.planner import Plan
from ..core.tools import Risk

APPROVAL_TIMEOUT_SEC = 120

# 종료하면 안 되는 프로세스 (소문자, .exe 포함)
PROTECTED_PROCESSES = frozenset({
    "explorer.exe", "csrss.exe", "winlogon.exe", "wininit.exe", "services.exe",
    "lsass.exe", "svchost.exe", "smss.exe", "dwm.exe", "system", "registry",
    "python.exe", "pythonw.exe", "py.exe", "llama-server.exe",
    "powershell.exe", "pwsh.exe", "cmd.exe", "conhost.exe", "windowsterminal.exe",
})


class Reply(Enum):
    APPROVE = "approve"
    DENY = "deny"
    OTHER = "other"


_APPROVE = {
    "ㅇㅇ", "ㅇ", "ㅇㅋ", "ㄱㄱ", "ㄱ", "응", "어", "엉", "웅", "네", "예", "넵", "넹", "옙",
    "그래", "좋아", "해", "해줘", "해봐", "해주세요", "실행", "실행해", "실행해줘", "진행",
    "진행해", "고", "ㄱㄱㄱ", "ok", "okay", "yes", "y", "go", "ㅇㅇ해", "ㅇㅇ해줘",
    "응해", "응해줘", "어해", "어해줘", "네해주세요", "ㅇㅇ실행", "그래해줘",
}
_DENY = {
    "ㄴㄴ", "ㄴ", "아니", "아니요", "아뇨", "놉", "노", "싫어", "취소", "하지마", "하지 마",
    "그만", "멈춰", "no", "n", "cancel", "ㄴㄴ취소",
}


def parse_reply(text: str) -> Reply:
    """승인 질문에 대한 대답을 해석한다. 애매하면 OTHER(새 요청으로 처리)."""
    t = re.sub(r"[\s.!~?,]+", "", text.strip().lower())
    t = re.sub(r"(요|용)$", "", t) if t not in _APPROVE | _DENY else t
    if t in _APPROVE:
        return Reply.APPROVE
    if t in _DENY:
        return Reply.DENY
    return Reply.OTHER


def fingerprint(plan: Plan) -> str:
    data = [{"tool": a.tool, "args": a.args, "resolved": plan.resolved.get(i)}
            for i, a in enumerate(plan.actions)]
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def needs_approval(plan: Plan) -> bool:
    # 위험 등급이 낮아도, 승인 전 대상 확정 단계에서 승인이 필요하다고 표시된 작업(승인 안 된 스킬 등)은 승인을 받는다
    return (plan.max_risk in (Risk.CHANGE, Risk.DANGER)
            or any(r.get("needs_approval") for r in plan.resolved.values()))


class SecurityError(Exception):
    """보안 규칙 위반으로 실행 거부."""


@dataclass
class PendingApproval:
    plan: Plan
    fp: str = ""
    created: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.fp = fingerprint(self.plan)

    def expired(self, now: float | None = None) -> bool:
        return ((now or time.monotonic()) - self.created) > APPROVAL_TIMEOUT_SEC


def authorize(plan: Plan, approved_fp: str | None) -> None:
    """실행 직전 최종 확인. 통과하지 못하면 SecurityError."""
    if needs_approval(plan):
        if approved_fp is None:
            raise SecurityError("승인되지 않은 변경 작업이에요.")
        if fingerprint(plan) != approved_fp:
            raise SecurityError("승인한 내용과 실행하려는 내용이 달라서 실행하지 않았어요.")


def check_terminate_target(image_names: list[str]) -> None:
    blocked = [n for n in image_names if n.lower() in PROTECTED_PROCESSES]
    if blocked:
        raise SecurityError(f"시스템 보호 대상이라 종료할 수 없어요: {', '.join(blocked)}")
