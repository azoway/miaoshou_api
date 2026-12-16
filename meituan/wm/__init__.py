"""wm-merchant 能力抽离：纯 Python 的登录态读取、Schema 查询与接口调用。

    from meituan.wm import WmClient

    client = WmClient()
    client.schema.groups                    # 全部业务域
    client.search("门店信息")                # 搜索接口
    client.call_data("poi", "get-poi-info-v2", poiId=35336827, fields="BASIC")
"""

from .auth import WmAuth, WmAuthError
from .client import WmApiError, WmClient
from .schema import WmSchema, WmSchemaError

__all__ = ["WmClient", "WmApiError", "WmAuth", "WmAuthError", "WmSchema", "WmSchemaError"]
