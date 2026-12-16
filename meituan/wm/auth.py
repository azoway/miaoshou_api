"""wm-merchant 登录态读取。

直接从 wm-merchant 落盘的两个文件读取，不经过 CLI 子进程：
- session.json      当前账号 / 当前门店 / 环境（~ /meituan/waimai/merchant/session.json）
- auth-token.json   accessToken（即 X-Epassport-Token）与 bsid

可用环境变量覆盖路径：WM_SESSION_FILE / WM_AUTH_TOKEN_FILE
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote

DEFAULT_SESSION_FILE = "~/meituan/waimai/merchant/session.json"
DEFAULT_TOKEN_FILE = "~/meituan/waimai/merchant/auth-token.json"


class WmAuthError(RuntimeError):
    """登录态文件缺失或格式异常。"""


def _read_json(path: Path) -> dict:
    if not path.exists():
        raise WmAuthError(
            f"未找到登录态文件 {path}。请先执行 wm-merchant auth 登录，"
            "或通过 WM_SESSION_FILE / WM_AUTH_TOKEN_FILE 指定路径。"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WmAuthError(f"登录态文件 {path} 读取失败：{exc}") from exc
    if not isinstance(data, dict):
        raise WmAuthError(f"登录态文件 {path} 结构异常")
    return data


@dataclass(frozen=True)
class WmAuth:
    acct_id: str
    acct_name: str
    wm_poi_id: str
    wm_poi_name: str
    is_chain: str
    env: str
    token: str
    bsid: str

    # ------------------------------------------------------------------
    # 加载
    # ------------------------------------------------------------------
    @classmethod
    def load(
        cls,
        session_file: Optional[str] = None,
        token_file: Optional[str] = None,
    ) -> "WmAuth":
        session_path = Path(session_file or os.environ.get("WM_SESSION_FILE") or DEFAULT_SESSION_FILE).expanduser()
        session = _read_json(session_path)

        if token_file:
            token_path = Path(token_file).expanduser()
        elif os.environ.get("WM_AUTH_TOKEN_FILE"):
            token_path = Path(os.environ["WM_AUTH_TOKEN_FILE"]).expanduser()
        else:
            # session.tokenRef.path 指向 token 文件，优先用它
            token_path = Path(DEFAULT_TOKEN_FILE).expanduser()
            ref = session.get("tokenRef") or {}
            if isinstance(ref, dict) and ref.get("path"):
                token_path = Path(str(ref["path"])).expanduser()

        token_data = _read_json(token_path)
        token_key = "accessToken"
        ref = session.get("tokenRef") or {}
        if isinstance(ref, dict) and ref.get("provider") == "file" and ref.get("key"):
            token_key = str(ref["key"])

        token = str(token_data.get(token_key) or "")
        bsid = str(token_data.get("bsid") or "")
        if not token:
            raise WmAuthError(f"{token_path} 中缺少 {token_key}，请重新登录 wm-merchant")

        return cls(
            acct_id=str(session.get("acctId") or ""),
            acct_name=str(session.get("acctName") or ""),
            wm_poi_id=str(session.get("wmPoiId") or ""),
            wm_poi_name=str(session.get("wmPoiName") or ""),
            is_chain=str(session.get("isChain") or ""),
            env=str(session.get("env") or "prod"),
            token=token,
            bsid=bsid,
        )

    # ------------------------------------------------------------------
    # 请求凭证
    # ------------------------------------------------------------------
    @property
    def cookie_header(self) -> str:
        """还原 wm-merchant 的 Cookie 请求头（7 个字段，'; ' 分隔）。"""
        fields = [
            ("acctId", self.acct_id),
            ("acctName", self.acct_name),
            ("bsid", self.bsid),
            ("isChain", self.is_chain),
            ("token", self.token),
            ("wmPoiId", self.wm_poi_id),
            ("set_info", self._set_info),
        ]
        return "; ".join(f"{k}={v}" for k, v in fields if v)

    @property
    def _set_info(self) -> str:
        """门店上下文：URL 编码的 {"wmPoiId": <int>}。"""
        if not self.wm_poi_id:
            return ""
        try:
            payload = json.dumps({"wmPoiId": int(self.wm_poi_id)})
        except ValueError:
            payload = json.dumps({"wmPoiId": self.wm_poi_id})
        return quote(payload)

    def masked(self) -> dict:
        """脱敏摘要，供日志/调试输出。"""

        def mask(value: str) -> str:
            if len(value) <= 8:
                return value
            return f"{value[:3]}…{value[-2:]}(len={len(value)})"

        return {
            "acctId": self.acct_id,
            "acctName": self.acct_name,
            "wmPoiId": self.wm_poi_id,
            "wmPoiName": self.wm_poi_name,
            "isChain": self.is_chain,
            "env": self.env,
            "token": mask(self.token),
            "bsid": mask(self.bsid),
        }
