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

## 目录结构

```
miaoshou_api/
├── config.py                 # 环境变量加载与自检
├── meituan/
│   ├── client.py             # HTTP 客户端
│   └── apis/                 # 业务接口模块
│       └── poi.py            # 门店接口示例
├── scripts/
│   └── example_list_pois.py  # 示例脚本
├── requirements.txt
└── .env.example
```

## 安全说明

`.env` 已在 `.gitignore` 中排除，禁止提交真实密钥、Token。新增脚本请沿用 `config.validate()` 做启动自检，不要把凭据写进代码。
