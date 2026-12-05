# 아르젠이 자동으로 만든 기능 (2026-12-05 20:46)
# 요청: 바탕화면에 텍스트 파일을 만든다. input은 '파일이름|내용' 형식. 같은 이름 파일이 있으면 덮어쓰지 않는다
DESCRIPTION = "바탕화면에 텍스트 파일을 생성합니다."

def run(args: dict) -> str:
    try:
        import os
        desktop_path = os.path.expanduser('~\\Desktop')
        file_name, content = args["input"].split('|', 1) if '|' in args["input"] else (args["input"], "")
        file_path = os.path.join(desktop_path, file_name)
        if os.path.exists(file_path):
            return "같은 이름의 파일이 이미 존재합니다. 덮어쓰지 않습니다."
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return f"{file_name} 파일이 성공적으로 생성되었습니다."
    except Exception as e:
        return f"오류가 발생했습니다: {str(e)}"
