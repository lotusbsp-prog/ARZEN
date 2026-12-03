# 아르젠이 자동으로 만든 기능 (2026-12-03 23:25)
# 요청: 바탕화면에 오늘 날짜(YYYY-MM-DD) 이름의 폴더를 만든다
DESCRIPTION = "바탕화면에 오늘 날짜로 이름된 폴더를 생성합니다"

def run(args: dict) -> str:
    import os
    from datetime import datetime
    
    desktop_path = args["folders"]["desktop"]
    date_str = datetime.now().strftime("%Y-%m-%d")
    folder_name = f"{date_str}_폴더"
    folder_path = os.path.join(desktop_path, folder_name)
    
    try:
        os.makedirs(folder_path, exist_ok=True)
        return f"바탕화면에 {date_str} 날짜로 이름된 폴더가 생성되었습니다."
    except Exception as e:
        return f"폴더 생성 실패: {str(e)}"
