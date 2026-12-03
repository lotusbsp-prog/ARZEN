"""스킬 실행기: 별도 프로세스에서 스킬 파일 하나를 실행하고 결과를 JSON 한 줄로 출력한다.

사용: python -I runner.py <스킬 파일>   (표준입력: {"input": ..., "folders": {...}})
스킬이 print를 해도 결과 줄과 섞이지 않게, 마지막 줄만 결과로 쓴다.
"""
import importlib.util
import io
import json
import sys
import traceback


def main() -> None:
    path = sys.argv[1]
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    args = json.loads(sys.stdin.read() or "{}")
    real_stdout = sys.stdout
    sys.stdout = io.StringIO()  # 스킬의 print는 버린다
    try:
        spec = importlib.util.spec_from_file_location("arzen_skill", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.run(args)
        out = {"ok": True, "result": "" if result is None else str(result)}
    except Exception as e:  # 스킬 오류는 결과로 전달
        out = {"ok": False, "error": f"{type(e).__name__}: {e}",
               "trace": traceback.format_exc(limit=3)}
    sys.stdout = real_stdout
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
