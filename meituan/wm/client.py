"""wm-merchant 能力的纯 Python 客户端。

不依赖 wm-merchant 子进程：登录态直接读本机文件（见 auth.py），
接口定义读 wm-merchant 的 Schema 缓存（见 schema.py），请求直连网关：

    GET/POST  {serviceConfig[env].address}{relativePath}

鉴权请求头（通过抓包 + 实测确认）：
    Cookie:            acctId / acctName / bsid / isChain / token / wmPoiId / set_info
    X-Epassport-Token: auth-token.json 中的 accessToken
    token:             同上（wm-merchant 原生请求会带）
    account-id:        当前账号 ID（缺了会被网关判定 "acctId 未注入"）
    wm-poi-id:         当前门店 ID

已知限制：部分接口（如 comment.comment-list、account.search-account-pois）
在网关层有风控，wm-merchant 会附带动态生成的 mtgsig 签名才能通过，纯 HTTP
直连会被 openresty 返回 403（WmApiError.code == "WAF_BLOCKED"）。这类接口
请继续用 CLI；未命中风控的接口（如 poi.get-poi-info-v2、account.query-account-pois）
可直接调用。

用法：
    from meituan.wm import WmClient
    client = WmClient()                                  # 自动读取 ~/meituan/waimai/merchant/
    data = client.call_data("poi", "get-poi-info-v2", poiId=35336827, fields="BASIC")
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from .auth import WmAuth, WmAuthError
from .schema import WmSchema, WmSchemaError

DEFAULT_TIMEOUT = 30.0
MAX_RETRIES = 2
USER_AGENT = "miaoshou_api/wm-client"

__all__ = ["WmClient", "WmApiError", "WmAuth", "WmAuthError", "WmSchema", "WmSchemaError"]


class WmApiError(RuntimeError):
    """接口调用失败。

    Attributes:
        code:       业务错误码（响应里的 code / errorInfo.errorCode）
        http_status: HTTP 状态码（网络异常时为 None）
        body:       解析后的响应体（或原始文本）
        hint:       服务端返回的 agentHint
    """

    def __init__(
        self,
        message: str,
        *,
        code: Any = None,
        http_status: Optional[int] = None,
        body: Any = None,
        hint: Optional[str] = None,
    ):
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.body = body
        self.hint = hint


class WmClient:
    def __init__(
        self,
        auth: Optional[WmAuth] = None,
        schema: Optional[WmSchema] = None,
        env: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = MAX_RETRIES,
    ):
        self.auth = auth or WmAuth.load()
        self.schema = schema or WmSchema.load()
        self.env = env or self.auth.env or "prod"
        self.timeout = timeout
        self.max_retries = max_retries

    # ------------------------------------------------------------------
    # 元信息
    # ------------------------------------------------------------------
    def describe(self, group: str, method: str) -> Dict[str, Any]:
        """返回方法的精简描述（用于调试 / 生成调用代码）。"""
        spec = self.schema.get(group, method)
        params = {}
        for name, p in (spec.get("parameters") or {}).items():
            if not isinstance(p, dict):
                continue
            params[name] = {
                "location": p.get("location"),
                "type": p.get("type"),
                "required": bool(p.get("required")),
                "description": (p.get("description") or "")[:160],
            }
        return {
            "group": group,
            "method": method,
            "httpMethod": spec.get("httpMethod"),
            "url": self._build_url(group, method, spec)[0],
            "authType": spec.get("authType"),
            "description": (spec.get("description") or "")[:400],
            "parameters": params,
            "body": self.schema.request_body(group, method),
        }

    def search(self, keyword: str) -> List[Tuple[str, str, str]]:
        return self.schema.search(keyword)

    # ------------------------------------------------------------------
    # 调用
    # ------------------------------------------------------------------
    def call(self, group: str, method: str, params: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Any:
        """调用接口，返回解析后的完整 JSON。

        params / kwargs 的业务参数会按 Schema 声明的 location 自动分流到
        path / query / body / header。
        """
        values: Dict[str, Any] = {}
        if params:
            values.update(params)
        values.update(kwargs)

        spec = self.schema.get(group, method)
        http_method = str(spec.get("httpMethod") or "GET").upper()
        definitions: Dict[str, Any] = spec.get("parameters") or {}

        path_values: Dict[str, Any] = {}
        query_pairs: List[Tuple[str, str]] = []
        body: Dict[str, Any] = {}
        extra_headers: Dict[str, str] = {}

        for name, value in values.items():
            if value is None:
                continue
            spec_param = definitions.get(name)
            if isinstance(spec_param, dict):
                location = spec_param.get("location") or ("query" if http_method == "GET" else "body")
            else:
                location = "query" if http_method == "GET" else "body"

            if location == "path":
                path_values[name] = value
            elif location == "query":
                query_pairs.extend(_query_pairs(name, value))
            elif location == "header":
                extra_headers[name] = str(value)
            elif name == "body" and isinstance(value, dict):
                # Schema 把整个请求体笼统声明为名为 body 的参数，这里展开合并
                body.update(value)
            else:
                body[name] = value

        # 按请求体字段声明做轻量类型纠正（主要照顾命令行 key=value 传入的字符串）
        if body:
            body_fields = self.schema.request_body(group, method) or {}
            for key, value in list(body.items()):
                declared = body_fields.get(key)
                if declared:
                    body[key] = _coerce(value, declared.get("type"))

        url, _ = self._build_url(group, method, spec, path_values)
        if query_pairs:
            url = f"{url}?{urlparse.urlencode(query_pairs, doseq=True)}"

        headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cookie": self.auth.cookie_header,
            # 实测：只有 Cookie 会报 50101（ePassport 鉴权错误），必须同时带 token 和 account-id
            "X-Epassport-Token": self.auth.token,
            "token": self.auth.token,
        }
        if self.auth.acct_id:
            headers["account-id"] = self.auth.acct_id
        if self.auth.wm_poi_id:
            headers["wm-poi-id"] = str(self.auth.wm_poi_id)
        headers.update(extra_headers)

        data: Optional[bytes] = None
        if body or http_method in ("POST", "PUT", "PATCH"):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        return self._request_with_retry(group, method, http_method, url, headers, data, spec)

    def call_data(self, group: str, method: str, params: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Any:
        """同 call，但只返回响应中的 data 字段。"""
        payload = self.call(group, method, params, **kwargs)
        return payload.get("data") if isinstance(payload, dict) else payload

    # ------------------------------------------------------------------
    # 内部：URL / 请求 / 重试
    # ------------------------------------------------------------------
    def _build_url(
        self,
        group: str,
        method: str,
        spec: Dict[str, Any],
        path_values: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, str]:
        svc = spec.get("serviceConfig") or {}
        entry = svc.get(self.env) or svc.get("default") or {}
        address = str(entry.get("address") or "").rstrip("/") if isinstance(entry, dict) else ""
        if not address:
            raise WmApiError(f"{group}.{method} 没有可用的服务地址（env={self.env}）")

        relative = str(spec.get("relativePath") or "")
        if not relative:
            # 少数方法只有完整 path，取 URL 的路径部分
            relative = urlparse.urlsplit(str(spec.get("path") or "")).path
        if not relative.startswith("/"):
            relative = "/" + relative

        for name, value in (path_values or {}).items():
            relative = relative.replace("{" + name + "}", urlparse.quote(str(value), safe=""))

        return address + relative, address

    def _request_with_retry(
        self,
        group: str,
        method: str,
        http_method: str,
        url: str,
        headers: Dict[str, str],
        data: Optional[bytes],
        spec: Dict[str, Any],
    ) -> Any:
        timeout = self.timeout
        spec_timeout = spec.get("timeout")  # 毫秒
        if isinstance(spec_timeout, (int, float)) and spec_timeout > 0:
            timeout = float(spec_timeout) / 1000.0

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            req = urlrequest.Request(url, data=data, method=http_method)
            for key, value in headers.items():
                req.add_header(key, value)
            try:
                with urlrequest.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                    return self._parse(group, method, raw, resp.status)
            except urlerror.HTTPError as exc:
                raw = exc.read().decode("utf-8", "replace") if hasattr(exc, "read") else ""
                if exc.code >= 500 and attempt < self.max_retries:
                    last_exc = exc
                    time.sleep(2 ** (attempt + 1))  # 2s / 4s
                    continue
                raise self._http_error(group, method, exc.code, raw) from None
            except (urlerror.URLError, TimeoutError, ConnectionError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise WmApiError(
                    f"{group}.{method} 网络异常：{getattr(exc, 'reason', exc)}"
                ) from None
        raise WmApiError(f"{group}.{method} 重试 {self.max_retries} 次后仍失败：{last_exc}")

    @staticmethod
    def _parse(group: str, method: str, raw: str, status: int) -> Any:
        try:
            payload = json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            raise WmApiError(
                f"{group}.{method} 返回非 JSON（HTTP {status}）：{raw[:200]}",
                http_status=status,
                body=raw,
            ) from None

        if isinstance(payload, dict):
            result = payload.get("result")
            if isinstance(result, str) and result.upper() not in ("SUCCESS", "PARTIAL_SUCCESS"):
                raise _api_error(group, method, payload, status)
            code = payload.get("code")
            if code is not None and str(code) not in ("0", "200", "SUCCESS"):
                raise _api_error(group, method, payload, status)
        return payload

    @staticmethod
    def _http_error(group: str, method: str, status: int, raw: str) -> WmApiError:
        if status == 403 and ("openresty" in raw.lower() or "403 forbidden" in raw.lower()):
            # 网关风控拦截：CLI 会为每个请求附带动态生成的 mtgsig 签名，纯 HTTP 拼不出来，
            # 也不应去伪造，这里给出明确提示而不是抛一坨 HTML。
            return WmApiError(
                f"{group}.{method} 被网关拦截（HTTP 403）：该接口需要客户端风控签名，"
                "直连 HTTP 暂不可用，请改用 wm-merchant 子命令",
                code="WAF_BLOCKED",
                http_status=status,
                body=raw[:200],
                hint="此类接口请使用 CLI 调用",
            )
        try:
            payload = json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            payload = raw
        if isinstance(payload, dict):
            return _api_error(group, method, payload, status)
        return WmApiError(
            f"{group}.{method} HTTP {status}：{raw[:160]}",
            http_status=status,
            body=payload,
        )


# ----------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------
def _api_error(group: str, method: str, payload: Dict[str, Any], status: int) -> WmApiError:
    code = payload.get("code")
    error_info = payload.get("errorInfo") if isinstance(payload.get("errorInfo"), dict) else {}
    if code is None:
        code = error_info.get("errorCode")
    message = payload.get("message") or payload.get("msg") or "unknown error"
    return WmApiError(
        f"{group}.{method} 失败：{message}（code={code}）",
        code=code,
        http_status=status,
        body=payload,
        hint=payload.get("agentHint") or error_info.get("reason"),
    )


def _coerce(value: Any, type_name: Optional[str]) -> Any:
    """按 Schema 声明的类型做最小化纠正，不改变已是目标类型的值。"""
    if value is None or type_name is None:
        return value
    if type_name == "string":
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        return value
    if type_name == "integer":
        if isinstance(value, str) and value.lstrip("-").isdigit():
            return int(value)
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    if type_name == "number":
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                return value
        return value
    if type_name == "boolean":
        if isinstance(value, str):
            if value.lower() in ("true", "1"):
                return True
            if value.lower() in ("false", "0"):
                return False
        return value
    return value


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _query_pairs(name: str, value: Any) -> List[Tuple[str, str]]:
    if isinstance(value, (list, tuple)):
        pairs: List[Tuple[str, str]] = []
        for item in value:
            if item is None:
                continue
            pairs.append((name, _scalar(item)))
        return pairs
    return [(name, _scalar(value))]
