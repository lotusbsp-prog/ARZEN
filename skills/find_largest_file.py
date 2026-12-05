# 아르젠이 자동으로 만든 기능 (2026-12-05 20:50)
# 요청: 다운로드 폴더에서 크기가 가장 큰 파일의 이름과 크기를 알려 준다
DESCRIPTION = "다운로드 폴더에서 크기가 가장 큰 파일의 이름과 크기를 알려 줍니다"

def run(args: dict) -> str:
    import os
    import stat
    
    folders = args["folders"]
    download_path = folders["downloads"]
    
    try:
        files = []
        for root, _, filenames in os.walk(download_path):
            for filename in filenames:
                file_path = os.path.join(root, filename)
                files.append((file_path, os.path.getsize(file_path)))
        
        if not files:
            return "다운로드 폴더에 파일이 없습니다."
        
        max_file = max(files, key=lambda x: x[1])
        return f"크기가 가장 큰 파일은 {os.path.basename(max_file[0])}로, 크기는 {max_file[1]} 바이트입니다."
    
    except Exception as e:
        return f"오류가 발생했습니다: {str(e)}"
