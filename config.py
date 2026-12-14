"""全局配置：从环境变量 / .env 读取，禁止硬编码密钥。"""

import os
from pathlib import Path

from dotenv import load_dotenv

# 加载项目根目录下的 .env（若存在）
ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

BASE_URL = os.getenv("MEITUAN_BASE_URL", "https://api.meituan.com").rstrip("/")
APP_ID = os.getenv("MEITUAN_APP_ID", "")
APP_SECRET = os.getenv("MEITUAN_APP_SECRET", "")
ACCESS_TOKEN = os.getenv("MEITUAN_ACCESS_TOKEN", "")

# 请求默认超时（秒）
DEFAULT_TIMEOUT = 10


def validate() -> None:
    """启动自检：缺少必要配置时给出明确提示。"""
    missing = [
        name
        for name, value in (
            ("MEITUAN_APP_ID", APP_ID),
            ("MEITUAN_APP_SECRET", APP_SECRET),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            "缺少必要配置: "
            + ", ".join(missing)
            + "。请复制 .env.example 为 .env 并填写。"
        )
