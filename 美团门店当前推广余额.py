#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""美团门店当前推广余额

数据来源
--------
1) 门店列表与登录态：复用本机已登录的外卖商家端 CLI（wm-merchant）
   - `wm-merchant session cookie`            -> Cookie 字典（不落盘）
   - `wm-merchant session list-poi --all --json` -> 账号下全部门店
2) 推广余额：调用推广余额接口，地址由环境变量 PROMOTION_BALANCE_API 配置。
   接口未配置时脚本只做流程验证（--dry-run 使用示例数据）。

用法
----
    python "美团门店当前推广余额.py"                     # 账号下全部门店
    python "美团门店当前推广余额.py" --poi 35336827      # 指定门店（可重复）
    python "美团门店当前推广余额.py" --limit 50           # 只查前 50 家
    python "美团门店当前推广余额.py" --dry-run            # 示例数据，验证流程
    python "美团门店当前推广余额.py" --json out.json --csv out.csv
    python "美团门店当前推广余额.py" --resume             # 跳过 progress.jsonl 中已完成门店

批量纪律
--------
- 并发默认 5，单门店失败重试 2 次（2s / 4s 指数退避），失败记入清单继续
- 每查完一家追加一行到 logs/promotion_balance_progress.jsonl，支持断点续跑
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib import error as urlerror
from urllib import request as urlrequest

ROOT = Path(__file__).resolve().parent
PROGRESS_FILE = ROOT / "logs" / "promotion_balance_progress.jsonl"
WM_MERCHANT = os.getenv("WM_MERCHANT_BIN", "wm-merchant")

# 余额接口配置（.env 中可覆盖）
# 例：PROMOTION_BALANCE_API=https://waimaieapp.meituan.com/api/xxx/promotion/balance
BALANCE_API_ENV = "PROMOTION_BALANCE_API"
DEFAULT_TIMEOUT = 10
MAX_RETRIES = 2
LOW_BALANCE_YUAN = 20.0


# ----------------------------------------------------------------------------
# 环境变量
# ----------------------------------------------------------------------------
def load_env() -> None:
    """极简 .env 加载（避免额外依赖）。"""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


# ----------------------------------------------------------------------------
# wm-merchant 取数层
# ----------------------------------------------------------------------------
class WmMerchantError(RuntimeError):
    pass


def _run_wm(args: List[str]) -> Any:
    """执行 wm-merchant 并解析 JSON 输出。"""
    cmd = [WM_MERCHANT] + args
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise WmMerchantError(
            f"未找到 {WM_MERCHANT}，请确认已安装外卖商家端 CLI 并在 PATH 中"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise WmMerchantError(f"{' '.join(cmd)} 执行超时") from exc

    stdout = (proc.stdout or "").strip()
    if proc.returncode != 0 and not stdout:
        raise WmMerchantError(
            f"{' '.join(cmd)} 执行失败（exit={proc.returncode}）："
            f"{(proc.stderr or '').strip()[:300]}"
        )
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise WmMerchantError(
            f"{' '.join(cmd)} 输出不是合法 JSON：{stdout[:200]}"
        ) from exc


def get_cookie_header() -> str:
    """复用 wm-merchant 登录态，拼成 Cookie 请求头。"""
    data = _run_wm(["session", "cookie"])
    if isinstance(data, dict) and "data" in data and isinstance(data["data"], dict):
        data = data["data"]
    if not isinstance(data, dict):
        raise WmMerchantError("session cookie 返回结构异常")

    parts = []
    for key, value in data.items():
        if isinstance(value, (str, int)) and str(value):
            parts.append(f"{key}={value}")
    if not parts:
        raise WmMerchantError("session cookie 未返回可用字段，请先 wm-merchant session from-e-auth 登录")
    return "; ".join(parts)


def list_pois() -> List[Dict[str, Any]]:
    """账号下全部门店。"""
    data = _run_wm(["session", "list-poi", "--all", "--json"])
    if isinstance(data, dict) and "data" in data and isinstance(data["data"], dict):
        data = data["data"]
    pois = data.get("list") if isinstance(data, dict) else None
    if not isinstance(pois, list):
        raise WmMerchantError("session list-poi 未返回门店列表")

    result = []
    for item in pois:
        if not isinstance(item, dict):
            continue
        result.append(
            {
                "poi_id": str(item.get("id") or item.get("wmPoiId") or ""),
                "poi_name": item.get("poiName") or item.get("wmPoiName") or "",
                "business": item.get("businessDesc") or "",
                "valid": item.get("valid"),
            }
        )
    return [p for p in result if p["poi_id"]]


# ----------------------------------------------------------------------------
# 余额接口层
# ----------------------------------------------------------------------------
def _http_post_json(url: str, payload: Dict[str, Any], cookie: str) -> Dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urlrequest.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("Cookie", cookie)
    with urlrequest.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"响应不是 JSON 对象：{raw[:200]}")
    return data


def _pick_number(obj: Any, keys: Iterable[str]) -> Optional[float]:
    """在嵌套 JSON 中按字段名找数值（不同网关字段名不一致，做容错）。"""
    if isinstance(obj, dict):
        for key in keys:
            value = obj.get(key)
            if isinstance(value, (int, float)):
                return float(value)
            if isinstance(value, str) and value.replace(".", "", 1).isdigit():
                return float(value)
        for value in obj.values():
            found = _pick_number(value, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _pick_number(value, keys)
            if found is not None:
                return found
    return None


def query_balance(poi_id: str, cookie: str) -> Dict[str, Any]:
    """查询单门店推广余额。接口未配置时抛错，由上层给出明确提示。"""
    api = os.getenv(BALANCE_API_ENV, "").strip()
    if not api:
        raise WmMerchantError(
            f"未配置 {BALANCE_API_ENV}，无法查询推广余额。"
            "请在 .env 中填写推广余额接口地址，或先用 --dry-run 验证流程。"
        )

    last_exc: Optional[Exception] = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = _http_post_json(api, {"wm_poi_id": poi_id}, cookie)
            balance = _pick_number(
                resp,
                ("balance", "promotion_balance", "account_balance", "available_amount", "remain_amount"),
            )
            if balance is None:
                raise ValueError(f"响应中未找到余额字段：{json.dumps(resp, ensure_ascii=False)[:200]}")
            return {"poi_id": poi_id, "balance": balance, "raw": resp}
        except (urlerror.HTTPError, urlerror.URLError, ValueError, json.JSONDecodeError) as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(2 ** (attempt + 1))  # 2s / 4s
    raise WmMerchantError(f"门店 {poi_id} 余额查询失败：{last_exc}")


def mock_balance(poi_id: str) -> float:
    """--dry-run 用的确定性示例数据。"""
    seed = int(hashlib.md5(poi_id.encode()).hexdigest()[:8], 16)
    return round(random.Random(seed).uniform(0, 500), 2)


# ----------------------------------------------------------------------------
# 进度落盘
# ----------------------------------------------------------------------------
def read_done_pois() -> set:
    done = set()
    if not PROGRESS_FILE.exists():
        return done
    for line in PROGRESS_FILE.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("ok") and rec.get("poi_id"):
            done.add(str(rec["poi_id"]))
    return done


def append_progress(record: Dict[str, Any]) -> None:
    PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with PROGRESS_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


# ----------------------------------------------------------------------------
# 展示
# ----------------------------------------------------------------------------
def _swidth(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _swidth(text))


def print_table(rows: List[Dict[str, Any]]) -> None:
    headers = ["序号", "门店ID", "门店名称", "余额(元)", "状态"]
    widths = [6, 10, 42, 10, 8]

    print("".join(_pad(h, w) for h, w in zip(headers, widths)))
    print("-" * sum(widths))
    for idx, row in enumerate(rows, 1):
        name = row["poi_name"]
        if _swidth(name) > widths[2]:
            # 按显示宽度截断
            out, width = "", 0
            for ch in name:
                w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
                if width + w > widths[2] - 1:
                    break
                out += ch
                width += w
            name = out + "…"
        if row["ok"]:
            balance = f"{row['balance']:.2f}"
            status = "偏低" if row["balance"] < LOW_BALANCE_YUAN else "正常"
        else:
            balance = "-"
            status = "失败"
        print(
            _pad(str(idx), widths[0])
            + _pad(row["poi_id"], widths[1])
            + _pad(name, widths[2])
            + _pad(balance, widths[3])
            + _pad(status, widths[4])
        )


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="美团门店当前推广余额")
    parser.add_argument("--poi", action="append", default=[], help="门店ID，可重复传入；不传则查账号下全部门店")
    parser.add_argument("--limit", type=int, default=0, help="最多查询多少家门店（0 表示不限）")
    parser.add_argument("--workers", type=int, default=5, help="并发数，默认 5")
    parser.add_argument("--dry-run", action="store_true", help="使用示例数据验证流程，不调用接口")
    parser.add_argument("--resume", action="store_true", help="跳过 progress.jsonl 中已成功的门店")
    parser.add_argument("--json", dest="json_out", help="结果同时写入指定 JSON 文件")
    parser.add_argument("--csv", dest="csv_out", help="结果同时写入指定 CSV 文件")
    return parser.parse_args()


def main() -> int:
    load_env()
    args = parse_args()

    # 1) 门店范围
    if args.poi:
        targets = [{"poi_id": str(p), "poi_name": "", "business": "", "valid": 1} for p in args.poi]
    else:
        try:
            targets = list_pois()
        except WmMerchantError as exc:
            print(f"[取门店失败] {exc}")
            return 2

    if args.limit > 0:
        targets = targets[: args.limit]
    if not targets:
        print("[无门店] 账号下没有可取数的门店")
        return 1

    if args.resume and not args.dry_run:
        done = read_done_pois()
        before = len(targets)
        targets = [t for t in targets if t["poi_id"] not in done]
        print(f"[断点续跑] 跳过已完成 {before - len(targets)} 家，剩余 {len(targets)} 家")

    print(f"[开始] 目标门店 {len(targets)} 家，并发 {args.workers}，模式 "
          f"{'示例数据(dry-run)' if args.dry_run else '接口查询'}")

    # 2) 登录态（dry-run 不需要）
    cookie = ""
    if not args.dry_run:
        try:
            cookie = get_cookie_header()
        except WmMerchantError as exc:
            print(f"[登录态获取失败] {exc}")
            return 2
        if not os.getenv(BALANCE_API_ENV, "").strip():
            print(
                f"[接口未配置] 未设置 {BALANCE_API_ENV}，无法查询真实余额。\n"
                f"  1) 在 .env 中填写 {BALANCE_API_ENV}=<推广余额接口地址>\n"
                f"  2) 或先用 --dry-run 验证流程"
            )
            return 2

    # 3) 批量查询
    rows: List[Dict[str, Any]] = []
    failures = 0
    started = time.time()

    def work(poi: Dict[str, Any]) -> Dict[str, Any]:
        poi_id = poi["poi_id"]
        if args.dry_run:
            balance = mock_balance(poi_id)
            return {"poi_id": poi_id, "poi_name": poi["poi_name"], "ok": True, "balance": balance}
        try:
            result = query_balance(poi_id, cookie)
            return {"poi_id": poi_id, "poi_name": poi["poi_name"], "ok": True, "balance": result["balance"]}
        except (WmMerchantError, urlerror.URLError) as exc:
            return {"poi_id": poi_id, "poi_name": poi["poi_name"], "ok": False, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(work, poi): poi for poi in targets}
        for done_idx, future in enumerate(as_completed(futures), 1):
            row = future.result()
            rows.append(row)
            if not row["ok"]:
                failures += 1
            append_progress(
                {
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "poi_id": row["poi_id"],
                    "ok": row["ok"],
                    "balance": row.get("balance"),
                }
            )
            if done_idx % 10 == 0 or done_idx == len(targets):
                print(f"  进度 {done_idx}/{len(targets)}，失败 {failures}")

    rows.sort(key=lambda r: (not r["ok"], r.get("balance", 1e18)))
    print()
    print_table(rows)
    print()
    total = sum(r["balance"] for r in rows if r["ok"])
    low = sum(1 for r in rows if r["ok"] and r["balance"] < LOW_BALANCE_YUAN)
    print(
        f"[汇总] 成功 {len(rows) - failures} 家，失败 {failures} 家，"
        f"合计余额 {total:.2f} 元，低于 {LOW_BALANCE_YUAN:.0f} 元 {low} 家，"
        f"耗时 {time.time() - started:.1f}s"
    )

    # 4) 落盘
    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[输出] JSON -> {path}")
    if args.csv_out:
        path = Path(args.csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["poi_id,poi_name,balance,ok,error"]
        for r in rows:
            name = (r["poi_name"] or "").replace(",", "，")
            lines.append(
                f"{r['poi_id']},{name},{r.get('balance', '')},{r['ok']},{r.get('error', '')}"
            )
        path.write_text("\n".join(lines), encoding="utf-8")
        print(f"[输出] CSV -> {path}")

    return 0 if failures == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
