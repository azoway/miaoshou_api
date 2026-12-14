"""业务接口示例：门店相关 API。

注意：以下 path 为占位路径，请按实际开放平台文档替换。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from meituan.client import MeituanClient


class PoiApi:
    """POI（门店）相关接口。"""

    def __init__(self, client: MeituanClient):
        self.client = client

    def list_pois(self, page: int = 1, page_size: int = 50) -> Any:
        """分页拉取门店列表（占位接口）。"""
        return self.client.get(
            "/poi/list",
            params={"page": page, "page_size": page_size},
        )

    def get_poi_detail(self, poi_id: str) -> Any:
        """查询单个门店详情（占位接口）。"""
        return self.client.get(f"/poi/{poi_id}")
