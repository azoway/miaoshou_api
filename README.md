# miaoshou_api

美团相关脚本集合：封装开放平台 / 商家端 API 调用，提供可复用的 HTTP 客户端与业务接口模块。

## 功能

- 统一的 HTTP 客户端（`meituan/client.py`）：base_url、超时、请求头、AccessToken 注入
- 参数签名（app_id + timestamp + 参数排序 + app_secret，MD5）
- 指数退避重试（网络错误与 5xx，最多 3 次：2s / 4s）
- 统一异常 `MeituanError`，携带状态码与响应体
- 配置从 `.env` 读取，密钥不入库
- 业务接口按模块拆分在 `meituan/apis/`

## 快速开始

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 填写 app_id / app_secret / access_token
python scripts/example_list_pois.py
```

## 脚本

### 美团门店当前推广余额.py

按门店批量查询推广账户余额，复用本机已登录的外卖商家端（wm-merchant）登录态。

```bash
python "美团门店当前推广余额.py"                 # 账号下全部门店
python "美团门店当前推广余额.py" --poi 35336827  # 指定门店，可重复
python "美团门店当前推广余额.py" --limit 50       # 只查前 50 家
python "美团门店当前推广余额.py" --dry-run        # 示例数据，验证流程
python "美团门店当前推广余额.py" --resume         # 断点续跑
python "美团门店当前推广余额.py" --json out.json --csv out.csv
```

门店列表来自 `wm-merchant session list-poi --all --json`；余额走 `.env` 中的
`PROMOTION_BALANCE_API`。未配置该变量时只做流程校验（需配合 `--dry-run`）。
并发默认 5，单店失败重试 2 次（2s/4s），逐店写入 `logs/promotion_balance_progress.jsonl`。

## wm-merchant 能力抽离（meituan.wm）

`meituan/wm/` 用纯 Python 标准库复刻了 wm-merchant 的核心能力，不需要起子进程，也不依赖 `requests`：

| 模块 | 作用 |
| --- | --- |
| `meituan/wm/auth.py` | 读取本机登录态（`~/meituan/waimai/merchant/session.json` + `auth-token.json`），拼出 `Cookie` 请求头，提供脱敏后的 `masked()` |
| `meituan/wm/schema.py` | 读取 wm-merchant 的接口定义缓存（`~/.mtwm_e_cli/cache/mtcli_cache.json`）：分组、方法、请求体字段、关键词搜索 |
| `meituan/wm/client.py` | 按 Schema 自动拼 URL / query / body / header，直连网关，统一解析响应与错误、2s/4s 退避重试 |
| `meituan/wm/__main__.py` | 命令行入口，方便探查与调试 |

```python
from meituan.wm import WmClient, WmAuth, WmApiError

WmAuth.load().masked()          # 查看当前登录账号/门店（Token、bsid 已脱敏）

client = WmClient()             # 自动读取登录态与 Schema
client.search("评论")            # 按关键词找接口
client.describe("poi", "get-poi-info-v2")   # 查看入参、请求体、URL

info = client.call_data("poi", "get-poi-info-v2", poiId=35336827, fields="BASIC")
ids = client.call_data("account", "query-account-pois", acctId=client.auth.acct_id)
```

也可以直接用命令行：

```bash
python -m meituan.wm whoami
python -m meituan.wm groups
python -m meituan.wm methods promotion
python -m meituan.wm search 账单
python -m meituan.wm describe comment comment-list
python -m meituan.wm call poi get-poi-info-v2 poiId=35336827 fields=BASIC
```

请求头规则（抓包 + 实测）：`Cookie`（acctId / acctName / bsid / isChain / token / wmPoiId / set_info 七段）、`X-Epassport-Token`（+ `token`）、`account-id` 缺一不可；只带 Cookie 会报 50101，缺 `account-id` 会报 `acctId 未注入`。另外从 `session.json` 读取 `tokenRef.path` 可定位 token 文件，也可用环境变量 `WM_SESSION_FILE` / `WM_AUTH_TOKEN_FILE` / `WM_SCHEMA_CACHE` 覆盖默认路径。

已验证可直连：`poi.get-poi-info-v2`、`account.query-account-pois`（返回 473 个门店 ID）。Schema 共 22 个分组 290 个方法，均可用 `describe` 查看。

已知限制：wm-merchant 会对每个请求额外附带动态生成的风控签名头 `mtgsig` 以及 `?csecplatform=7&csecversion=1.5.1`、`agent-name` 等，部分接口在网关层校验该签名。缺少签名的直连会被 openresty 拦截返回 HTTP 403（`X-Forbid-Code`），例如 `comment.comment-list`、`account.search-account-pois`。SDK 不伪造该签名，遇到时抛出 `WmApiError(code="WAF_BLOCKED")` 并提示改用 wm-merchant 对应子命令。另外 Schema 的 `path` 字段常是测试环境地址，SDK 按 `serviceConfig[env].address + relativePath` 取线上地址。

## 目录结构

```
miaoshou_api/
├── config.py                      # 环境变量加载与自检
├── 美团门店当前推广余额.py          # 门店推广余额批量查询
├── meituan/
│   ├── client.py                  # HTTP 客户端
│   ├── wm/                        # wm-merchant 能力抽离（纯标准库）
│   │   ├── auth.py                # 登录态读取、Cookie 拼装
│   │   ├── schema.py              # 接口定义缓存
│   │   ├── client.py              # 直连网关的 WmClient
│   │   └── __main__.py            # python -m meituan.wm 入口
│   └── apis/                      # 业务接口模块
│       └── poi.py                 # 门店接口示例
├── scripts/
│   └── example_list_pois.py       # 示例脚本
├── requirements.txt
└── .env.example
```

## 安全说明

`.env` 已在 `.gitignore` 中排除，禁止提交真实密钥、Token。新增脚本请沿用 `config.validate()` 做启动自检，不要把凭据写进代码。
