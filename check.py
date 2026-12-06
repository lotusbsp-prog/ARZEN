"""아르젠 설치 점검. 사용: python check.py  (또는 scripts\\check.bat)"""
from __future__ import annotations

import sys
from pathlib import Path

from arzen.doctor import FAIL, report, run_checks

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    checks = run_checks(ROOT)
    print(report(checks))
    sys.exit(1 if any(c.status == FAIL for c in checks) else 0)
