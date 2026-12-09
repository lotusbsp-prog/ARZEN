"""아르젠 기능 점검. 사용: python selftest.py  (또는 scripts\\selftest.bat)"""
from __future__ import annotations

import sys
from pathlib import Path

from arzen.doctor import FAIL
from arzen.selftest import report, run_selftest

ROOT = Path(__file__).resolve().parent

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    checks = run_selftest(ROOT)
    print(report(checks))
    sys.exit(1 if any(c.status == FAIL for c in checks) else 0)
