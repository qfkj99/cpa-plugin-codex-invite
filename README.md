# Codex Invite Python

这个项目是独立 Python 网页应用，可以像原 CPA 插件一样连接 CPA，自动读取 CPA 中的 Codex 账号信息，再发送 Codex 邀请。

后端调用的邀请接口是：

```text
POST https://chatgpt.com/backend-api/wham/referrals/invite
```

## 运行

需要 Python 3.10 或更高版本，不依赖第三方包。

```bash
python app.py
```

然后打开：

```text
http://127.0.0.1:8765
```

## CPA 自动模式

网页里填写：

- `CPA 地址`：例如 `http://127.0.0.1:8317`
- `CPA 管理密钥`：CPA Management API 的管理密钥，可以直接填 key，也可以填 `Bearer ...`

点击 `加载账号` 后，应用会调用：

```text
GET <CPA地址>/v0/management/auth-files
GET <CPA地址>/v0/management/auth-files/download?name=<账号文件名>
```

它会自动读取：

- `access_token`
- `account_id` / `chatgpt_account_id`
- `email`
- `proxy_url` / `proxy` / `http_proxy` / `https_proxy`

选中账号后，如果 CPA auth 文件或账号列表里有代理字段，页面会自动填入 `Proxy URL`。

## 手动 Token 模式

如果不连接 CPA，可以点击 `手动 Token`，直接填写：

- `Access Token`：必填，Codex/ChatGPT OAuth access token。
- `ChatGPT Account ID`：建议填写，会作为 `Chatgpt-Account-Id` 请求头发送。
- `Proxy URL`：可选，例如 `http://user:pass@45.56.156.121:6011`。

## 邀请参数

- `邮箱地址`：必填，支持逗号、空格、换行分隔。
- `Cookie`：可选。
- `Referral Key`：默认 `codex_referral_persistent_invite`。
- `Base URL`：默认 `https://chatgpt.com`。
- `Language`：默认 `zh-CN`。
- `Originator`：默认 `Codex Desktop`。
- `User-Agent`：默认 `Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36`。

## 本地 API

```text
POST /api/cpa/accounts
POST /api/cpa/credential
POST /api/invite
```

邀请请求示例：

```json
{
  "cpa_origin": "http://127.0.0.1:8317",
  "management_key": "management-key",
  "auth_name": "codex-account.json",
  "emails_text": "user@example.com\nteammate@example.com",
  "referral_key": "codex_referral_persistent_invite",
  "base_url": "https://chatgpt.com",
  "proxy_url": "",
  "language": "zh-CN",
  "originator": "Codex Desktop",
  "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
  "cookie": "",
  "max_emails": 10
}
```

## 测试

```bash
python -m unittest
```
