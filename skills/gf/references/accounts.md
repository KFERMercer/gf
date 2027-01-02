# 账号模型

## 登录态存储

- 磁盘：系统配置目录。Linux 是 `~/.config/gf/`，macOS 是 `~/Library/Application Support/gf/`，Windows 是 `%LOCALAPPDATA%\gf\`。可用 `GOOFISH_COOKIES_PATH` 覆盖。
- 内存：`Session.http.cookies`（requests 的 CookieJar）。
- `gf auth status` 只读，返回 `{unb, tracknick, nick, valid}`，失效时另有 `error`；非空身份字段默认用 `**REDACTED**` 脱敏，当用户明确要求时可用 `--show-sensitive` 显示原值。
- `gf auth refresh` 打开浏览器刷新 cookie 并回写，成功后返回同样的字段，同样支持 `--show-sensitive`。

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

1. 跑 `gf auth refresh`，让浏览器再刷一次 cookie。它要求有可用浏览器，
   怎么选见 `SKILL.md` 的“浏览器依赖”一节。系统有 Chromium 可执行文件时，用
   `GOOFISH_CHROME_PATH` 指向它；都没有时报告用户并安装 Playwright 自带的 Chromium，
   再重试。
2. 刷新成功就接着做原来的任务。刷新报错就做第 3 步。
3. 刷新失败说明免密登录也不可用，常见于换电脑、清掉 cookie 或首次使用。按条件选：
   - 有可见浏览器时跑 `gf auth login --qr`：命令打开浏览器窗口，用户扫码，
     默认等 120 秒，用户扫码慢时加 `--qr-timeout 600`，或设 `GOOFISH_QR_TIMEOUT`。
     窗口不在用户眼前时，能截图就把二维码发给用户；截不到就改用下面的导入方式。
   - 没有桌面环境（无桌面、容器、远程服务器）时，不要开 headless 浏览器。装虚拟显示
     Xvfb，让浏览器跑在虚拟显示上，再跑 `gf auth login --qr` 并截图。浏览器按
     `SKILL.md` 的“浏览器依赖”一节选，命令前带上对应的环境变量。
   - 用户不便配合或装不了 Xvfb 时，改用用户的真实浏览器通过 CDP 接入，或用户导出 cookie
     后用 `gf auth login <文件>` 导入。导入要求 cookie 里含 `unb` 和 `_m_h5_tk`。
4. 扫完或导入后重跑 `gf auth status`，`valid` 是 `true` 才回去做原来的任务。

本机浏览器已登录闲鱼时，用 `gf auth login --browser auto` 直接导入 cookie，不用扫码。只在本机可用。
