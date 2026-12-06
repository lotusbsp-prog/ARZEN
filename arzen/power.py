"""전원 상태 확인: 배터리로 돌아가면 노트북 성능이 크게 떨어지므로 시작할 때 알려 준다.

측정 기록 (보조 PC, Qwen3-4B Q4_K_M, 답변 생성 속도):
- 배터리 / 기본 전원 모드: 초당 3.74토큰
- 충전 + 최고 성능 모드: 초당 16.89토큰 (약 4.5배)
"""
from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class PowerStatus:
    on_ac: bool | None        # 충전기 연결 여부 (None: 알 수 없음)
    percent: int | None       # 배터리 잔량
    saver: bool               # 절전 모드(배터리 절약) 켜짐
    no_battery: bool          # 배터리가 없는 기기 (데스크톱)


def power_status() -> PowerStatus | None:
    """Windows 전원 상태. 다른 OS이거나 확인 실패하면 None."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", wintypes.BYTE),
            ("BatteryFlag", wintypes.BYTE),
            ("BatteryLifePercent", wintypes.BYTE),
            ("SystemStatusFlag", wintypes.BYTE),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    s = SYSTEM_POWER_STATUS()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
    except (AttributeError, OSError):
        return None
    ac = s.ACLineStatus & 0xFF
    flag = s.BatteryFlag & 0xFF
    pct = s.BatteryLifePercent & 0xFF
    return PowerStatus(
        on_ac={0: False, 1: True}.get(ac),
        percent=None if pct == 255 else pct,
        saver=(s.SystemStatusFlag & 0xFF) == 1,
        no_battery=flag == 128,
    )


def power_short(status: PowerStatus | None) -> str | None:
    """상태 표시줄용 짧은 문구."""
    if status is None or status.no_battery:
        return None
    if status.on_ac is False:
        return f"배터리 {status.percent}%" if status.percent is not None else "배터리 사용 중"
    if status.saver:
        return "절전 모드"
    return None


def power_warning(status: PowerStatus | None) -> str | None:
    if status is None or status.no_battery:
        return None
    if status.on_ac is False:
        pct = f" (잔량 {status.percent}%)" if status.percent is not None else ""
        return (f"배터리로 동작 중이에요{pct}. 충전기를 연결하고 전원 모드를 '최고 성능'으로 하면 "
                "응답이 훨씬 빨라져요. (이 노트북 측정: 약 4.5배)")
    if status.saver:
        return "절전 모드가 켜져 있어서 응답이 느릴 수 있어요."
    return None
