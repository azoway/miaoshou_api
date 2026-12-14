"""美团 API HTTP 客户端。

特性：
- 统一 base_url / 超时 / 请求头
- AccessToken 自动注入
- 指数退避重试（仅对网络错误与 5xx）
- 统一异常 MeituanError，携带 HTTP 状态码与响应体
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, Optional

import requests

from config import ACCESS_TOKEN, APP_ID, APP_SECRET, BASE_URL, DEFAULT_TIMEOUT


class MeituanError(Exception):
    """API 调用失败。

    Attributes:
        status_code: HTTP 状态码（网络错误时为 None）
        body: 解析后的响应体（无法解析时为原始文本）
    """

    def __init__(self, message: str, status_code: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class MeituanClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        app_id: str = APP_ID,
        app_secret: str = APP_SECRET,
        access_token: str = ACCESS_TOKEN,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = 3,
    ):
        if not app_id or not app_secret:
            raise MeituanError("缺少 app_id / app_secret，请检查 .env 配置")
        self.base_url = base_url.rstrip("/")
        self.app_id = app_id
        self.app_secret = app_secret
        self.access_token = access_token
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "miaoshou_api/0.1",
            }
        )

    # ------------------------------------------------------------------
    # 签名（按美团开放平台通用规则：参数排序 + app_secret 拼接后 MD5）
    # ------------------------------------------------------------------
    def _sign(self, params: Dict[str, Any]) -> str:
        if not params:
            return ""
        raw = "&".join(f"{k}={params[k]}" for k in sorted(params))
        raw = f"{raw}{self.app_secret}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()

    def _build_params(self, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        merged: Dict[str, Any] = dict(params or {})
        merged.setdefault("app_id", self.app_id)
        merged.setdefault("timestamp", int(time.time()))
        if self.access_token:
            merged.setdefault("access_token", self.access_token)
        merged["sign"] = self._sign(merged)
        return merged

    # ------------------------------------------------------------------
    # 请求
    # ------------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        request_params = self._build_params(params)

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.request(
                    method,
                    url,
                    params=request_params,
                    json=data,
                    timeout=self.timeout,
                    **kwargs,
                )
                if resp.status_code >= 500 and attempt < self.max_retries - 1:
                    raise requests.HTTPError(
                        f"server error {resp.status_code}", response=resp
                    )
                if resp.status_code >= 400:
                    raise MeituanError(
                        f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:500]}",
                        status_code=resp.status_code,
                        body=self._safe_json(resp),
                    )
                return self._safe_json(resp)
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
                last_exc = exc
                if attempt == self.max_retries - 1:
                    break
                time.sleep(2 ** attempt)  # 2s / 4s 指数退避
        raise MeituanError(f"{method} {path} 网络异常: {last_exc}")

    @staticmethod
    def _safe_json(resp: requests.Response) -> Any:
        try:
            return resp.json()
        except (json.JSONDecodeError, ValueError):
            return resp.text

    # ------------------------------------------------------------------
    # 便捷方法
    # ------------------------------------------------------------------
    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)
