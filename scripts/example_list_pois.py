"""示例脚本：拉取门店列表并打印。

用法：
    cp .env.example .env   # 填写 app_id / app_secret / access_token
    python -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    python scripts/example_list_pois.py
"""

import sys
from pathlib import Path

# 允许直接以脚本方式运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import validate  # noqa: E402
from meituan.apis.poi import PoiApi  # noqa: E402
from meituan.client import MeituanClient, MeituanError  # noqa: E402


def main() -> None:
    try:
        validate()
    except RuntimeError as exc:
        print(f"[配置检查失败] {exc}")
        return

    client = MeituanClient()
    poi_api = PoiApi(client)
    try:
        result = poi_api.list_pois(page=1, page_size=10)
        print(result)
    except MeituanError as exc:
        print(f"[API 调用失败] {exc} (status={exc.status_code})")


if __name__ == "__main__":
    main()
