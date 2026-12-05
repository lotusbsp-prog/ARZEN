# 아르젠이 자동으로 만든 기능 (2026-12-05 20:58)
# 요청: 고침: 크기를 MB 단위로 보여 준다
# 아르젠이 자동으로 만든 기능 (2026-12-05 20:50)
# 요청: 다운로드 폴더에서 크기가 가장 큰 파일의 이름과 크기를 알려 줍니다
DESCRIPTION = "다운로드 폴더에서 크기가 가장 큰 파일의 이름과 크기를 MB 단위로 알려 줍니다"

def run(args: dict) -> str:
    import os
    
    folders = args["folders"]
    download_path = folders["downloads"]
    
    try:
        files = []
        for root, _, filenames in os.walk(download_path):
            for filename in filenames:
                file_path = os.path.join(root, filename)
                size_bytes = os.path.getsize(file_path)
                size_mb = size_bytes / 1024 / 1024
                files.append((file_path, size_mb))
        
        if not files:
            return "다운로드 폴더에 파일이 없습니다."
        
        max_file = max(files, key=lambda x: x[1])
        file_name = os.path.basename(max_file[0])
        size_mb = round(max_file[1], 1)
        return f"크기가 가장 큰 파일은 {file_name}으로, 크기는 {size_mb} MB입니다."
    
    except Exception as e:
        return f"오류가 발생했습니다: {str(e)}"
