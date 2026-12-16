"""命令行入口：不依赖 wm-merchant 也能查 Schema、调接口。

    python -m meituan.wm whoami
    python -m meituan.wm groups
    python -m meituan.wm methods poi
    python -m meituan.wm describe poi get-poi-info-v2
    python -m meituan.wm search 门店信息
    python -m meituan.wm call poi get-poi-info-v2 poiId=35336827 fields=BASIC
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict, List

from .auth import WmAuth, WmAuthError
from .client import WmApiError, WmClient
from .schema import WmSchemaError


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _parse_value(raw: str) -> Any:
    """命令行参数解析：合法 JSON 字面量（数字/布尔/数组/对象）按 JSON，否则按字符串。"""
    try:
        value = json.loads(raw)
    except (ValueError, json.JSONDecodeError):
        return raw
    return value


def main(argv: List[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0

    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "whoami":
            _print_json(WmAuth.load().masked())
            return 0

        client = WmClient()

        if cmd == "groups":
            for group in client.schema.groups:
                print(f"{group:20s} {len(client.schema.methods(group))} methods")
            return 0

        if cmd == "methods":
            if not rest:
                print("用法: python -m meituan.wm methods <group>")
                return 2
            methods = client.schema.methods(rest[0])
            for name in sorted(methods):
                spec = methods[name]
                desc = (spec.get("description") or "").strip().splitlines()[0][:60] if spec.get("description") else ""
                print(f"{name:45s} {spec.get('httpMethod', ''):6s} {desc}")
            return 0

        if cmd == "describe":
            if len(rest) < 2:
                print("用法: python -m meituan.wm describe <group> <method>")
                return 2
            _print_json(client.describe(rest[0], rest[1]))
            return 0

        if cmd == "search":
            if not rest:
                print("用法: python -m meituan.wm search <keyword>")
                return 2
            hits = client.search(" ".join(rest))
            for group, name, desc in hits[:50]:
                first = desc.splitlines()[0][:70] if desc else ""
                print(f"{group}.{name}  {first}")
            print(f"-- 共 {len(hits)} 条")
            return 0

        if cmd == "call":
            if len(rest) < 2:
                print("用法: python -m meituan.wm call <group> <method> [key=value ...]")
                return 2
            group, method = rest[0], rest[1]
            params: Dict[str, Any] = {}
            for item in rest[2:]:
                if "=" not in item:
                    print(f"参数格式应为 key=value：{item}")
                    return 2
                key, _, value = item.partition("=")
                params[key] = _parse_value(value)
            _print_json(client.call(group, method, params))
            return 0

        print(f"未知子命令：{cmd}\n")
        print(__doc__.strip())
        return 2
    except (WmApiError, WmAuthError, WmSchemaError, KeyError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
