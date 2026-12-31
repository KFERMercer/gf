# 账号模型

## 登录态存储

- 磁盘：系统配置目录。Linux 是 `~/.config/gf/`，macOS 是 `~/Library/Application Support/gf/`，Windows 是 `%LOCALAPPDATA%\gf\`。可用 `GOOFISH_COOKIES_PATH` 覆盖。
- 内存：`Session.http.cookies`（requests 的 CookieJar）。
- `gf auth status` 只读，返回 `{unb, tracknick, nick, valid}`，失效时另有 `error`；非空身份字段默认用 `**REDACTED**` 脱敏，当用户明确要求时可用 `--show-sensitive` 显示原值。
- `gf auth status refresh` 打开浏览器刷新 cookie 并回写，成功后返回同样的字段，同样支持 `--show-sensitive`。

## 关键 cookie 字段

| cookie | 用途 | 失效表现 |
|---|---|---|
| `_m_h5_tk` | h5 mtop 签名（**10 分钟** TTL） | `FAIL_SYS_TOKEN_EXOIRED`（拼写来自服务端，不是笔误） |
| `unb` | 用户 id | 无 |
| `cookie2` | 真正的 session token | `FAIL_SYS_SESSION_EXPIRED` |
| `sgcookie / _tb_token_` | 完整 session 依赖的 cookie | 同上 |
| `x5sec` | 风控通行证（可选） | 遇到 RGV587 风险时要重新导入 |
| `tracknick` | 昵称跟踪 | 无 |

## 自动续期流程

```
mtop 调用 → FAIL_SYS_TOKEN_EXOIRED
   ↓
refresh_cookies_via_browser（自动）
   ↓
Playwright goto 首页 → 若弹 #alibaba-login-box → 点"快速进入"免密登录
   ↓
goto /bought 触发完整 session cookie 下发 → 合并回 session → 重试原请求
```

其他命令的 mtop 调用会自动刷新登录态。命令以退出码 `77` 结束时，Agent 按顺序做：

1. 跑 `gf auth status refresh`，让浏览器再刷一次 cookie。它要求有可用浏览器，
   怎么选见 `SKILL.md` 的“浏览器依赖”一节。
2. 刷新成功就接着做原来的任务。刷新报错就做第 3 步。
3. 刷新失败说明免密登录也不可用，常见于换电脑、清掉 cookie 或首次使用。跑
   `gf auth login --qr`：命令打开浏览器窗口，用户扫码，默认等 120 秒，
   可用 `GOOFISH_QR_TIMEOUT` 调整。浏览器窗口不一定在用户眼前，环境里有
   截图工具就截下图里的二维码，连图片一起发给用户。用哪个工具由 Agent 自己定。
4. 扫完重跑 `gf auth status`，`valid` 是 `true` 才回去做原来的任务。

本机浏览器已登录闲鱼时，用 `gf auth login --browser auto` 直接导入 cookie，不用扫码。

## 环境变量

| 变量 | 作用 |
|---|---|
| `GOOFISH_COOKIES_PATH` | 自定义 cookies.json 路径 |
| `GOOFISH_AUTO_REFRESH_TOKEN=0` | 关掉自动刷新（CI 用） |
| `GOOFISH_QR_TIMEOUT=N` | 扫码超时秒数（默认 120） |
| `GOOFISH_HEADLESS=1` | 浏览器 headless（会触发风控，慎用） |
| `GOOFISH_CHROME_CHANNEL=chromium` | 无系统 Chrome 时改用 Playwright 自带 Chromium（默认 `chrome`；空串不传 channel；指纹更容易触发风控） |
| `GOOFISH_CHROME_PATH=/path/to/chrome` | 指定浏览器可执行路径，优先于 `GOOFISH_CHROME_CHANNEL` |
| `GOOFISH_NO_CHROME_BOOTSTRAP=1` | 禁止从本机 Chrome 自动抓 cookie |
| `GOOFISH_BROWSER` | 浏览器模式：`managed`（默认）、`external` 或 `external:主机:端口`（默认 `127.0.0.1:9222`） |
