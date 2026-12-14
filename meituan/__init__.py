"""美团 API 脚本库：统一的 HTTP 客户端与常用接口封装。"""

from .client import MeituanClient, MeituanError

__all__ = ["MeituanClient", "MeituanError"]
