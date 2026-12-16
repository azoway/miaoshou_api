"""wm-merchant 接口 Schema。

wm-merchant 的动态命令（mtcli）由一份 JSON Schema 驱动，缓存在：
    ~/.mtwm_e_cli/cache/mtcli_cache.json

结构： {schema: {group: {description, methods: {name: {httpMethod, relativePath,
        parameters, serviceConfig, ...}}}}}

可用环境变量覆盖路径：WM_SCHEMA_CACHE
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_CACHE_FILE = "~/.mtwm_e_cli/cache/mtcli_cache.json"


class WmSchemaError(RuntimeError):
    """Schema 缓存缺失或格式异常。"""


class WmSchema:
    def __init__(self, groups: Dict[str, Any]):
        self._groups = groups

    # ------------------------------------------------------------------
    # 加载
    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: Optional[str] = None) -> "WmSchema":
        cache = Path(path or os.environ.get("WM_SCHEMA_CACHE") or DEFAULT_CACHE_FILE).expanduser()
        if not cache.exists():
            raise WmSchemaError(
                f"未找到 wm-merchant Schema 缓存 {cache}。"
                "请先运行一次 wm-merchant（如 wm-merchant schema poi）生成缓存，"
                "或用 WM_SCHEMA_CACHE 指定路径。"
            )
        try:
            raw = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WmSchemaError(f"Schema 缓存 {cache} 读取失败：{exc}") from exc
        groups = raw.get("schema") if isinstance(raw, dict) else None
        if not isinstance(groups, dict):
            raise WmSchemaError("Schema 缓存结构异常：缺少 schema 字段")
        return cls(groups)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @property
    def groups(self) -> List[str]:
        return sorted(self._groups.keys())

    def methods(self, group: str) -> Dict[str, Any]:
        if group not in self._groups:
            raise KeyError(f"未知 group: {group}；可选：{', '.join(self.groups)}")
        return self._groups[group].get("methods") or {}

    def get(self, group: str, method: str) -> Dict[str, Any]:
        methods = self.methods(group)
        if method not in methods:
            names = ", ".join(sorted(methods.keys())[:12])
            raise KeyError(f"group {group} 下没有方法 {method}；例如：{names} …")
        return methods[method]

    def request_body(self, group: str, method: str) -> Optional[Dict[str, Dict[str, Any]]]:
        """解析 POST/PUT 方法的请求体字段（Schema 里 request.$ref -> definitions）。

        返回 {字段名: {type, required, description}}；没有请求体定义时返回 None。
        """
        spec = self.get(group, method)
        ref = spec.get("request")
        if not isinstance(ref, dict) or not ref.get("$ref"):
            return None
        defs = self._groups[group].get("definitions") or {}
        definition = defs.get(ref["$ref"])
        if not isinstance(definition, dict):
            return None
        props = definition.get("properties") or {}
        required = set(definition.get("required") or [])
        fields: Dict[str, Dict[str, Any]] = {}
        for name, prop in props.items():
            if not isinstance(prop, dict):
                continue
            type_name = prop.get("type")
            if not type_name:
                if "$ref" in prop:
                    type_name = "object"
                elif "items" in prop:
                    type_name = "array"
            fields[name] = {
                "type": type_name,
                "required": name in required,
                "description": (prop.get("description") or "")[:160],
            }
        return fields

    def search(self, keyword: str) -> List[Tuple[str, str, str]]:
        """按关键字匹配 group / 方法名 / 描述，返回 (group, method, description)。"""
        kw = keyword.strip().lower()
        hits: List[Tuple[str, str, str]] = []
        for group in self.groups:
            for name, spec in self.methods(group).items():
                haystack = f"{group} {name} {spec.get('description') or ''}".lower()
                if kw in haystack:
                    hits.append((group, name, (spec.get("description") or "").strip()))
        return hits
