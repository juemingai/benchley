"""用独立临时数据库启动真实后端，退出时清理模拟任务。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

if __name__ == "__main__":
    if not Path("frontend/dist/index.html").is_file():
        raise SystemExit("请先在 frontend 目录运行 npm run build")
    with TemporaryDirectory(prefix="benchley-e2e-") as data:
        os.environ["BENCHLEY_DATA_DIR"] = data
        uvicorn.run(
            "backend.main:app",
            app_dir=".",
            host="127.0.0.1",
            port=18890,
            workers=1,
            log_level="warning",
            access_log=False,
        )
