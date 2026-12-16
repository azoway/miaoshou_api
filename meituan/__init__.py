"""美团 API 脚本库。

- meituan.client  ：通用 HTTP 客户端（依赖 requests）
- meituan.wm      ：wm-merchant 能力抽离（仅标准库）
- meituan.apis    ：业务接口模块
"""

from typing import Any

__all__ = ["MeituanClient", "MeituanError"]


def __getattr__(name: str) -> Any:
    # 延迟导入：避免仅使用 meituan.wm 时也强依赖 requests
    if name in ("MeituanClient", "MeituanError"):
        from . import client as _client

        return getattr(_client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
