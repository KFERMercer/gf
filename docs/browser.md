# 浏览器模式

gf 按 `GOOFISH_BROWSER` 选择浏览器路径：

| 值 | 行为 |
|---|---|
| `managed` | 默认。gf 用 Playwright 启动系统 Chrome，每个命令用临时 profile，注入 CLI 登录态，命令结束关闭。 |
| `external` | 连接外部浏览器，通过 CDP 复用它的页面和登录态。 |

不设置时用 `managed`。`playwright`、`local`、`chrome` 是 `managed` 的别名。
`external` 默认连接 `127.0.0.1:9222`。

后端选错或外部浏览器不可用时直接报错，不回退到另一条路径。

## managed

默认使用系统 Chrome（`channel=chrome`）。也可以用环境变量指定：

- `GOOFISH_CHROME_PATH=/path/to/chrome`：指定可执行文件，优先于 channel。
- `GOOFISH_CHROME_CHANNEL=chromium`：使用 Playwright 自带的 Chromium（需先 `playwright install chromium`，指纹更易被风控）。环境里没有可用浏览器时，报告用户并安装它。`playwright` 不在 `PATH` 时，用 gf 所在环境的 Python 跑 `python -m playwright install chromium`。空串不传 channel。
- `GOOFISH_HEADLESS=1`：无窗口启动 managed 浏览器，容易触发风控。不要用。Linux 无桌面时装 Xvfb 虚拟显示，浏览器按有窗口模式运行。见 [Agent 安装指南](agent-install.md) 第 3 节。

`GOOFISH_CHROME_PATH` 和 `GOOFISH_CHROME_CHANNEL` 只影响当前进程，每条命令都要带上。两个同时设置时，前者优先。

每个命令使用独立临时 profile，避免 SingletonLock；登录态从 CLI 的登录文件注入。

Linux 没有 `DISPLAY` 和 `WAYLAND_DISPLAY` 时，如果系统装了 Xvfb，gf 会自动启动临时虚拟显示，浏览器仍按有窗口模式运行。需要自己截图时，手动启动 Xvfb 并设 `DISPLAY`。

## external

外部浏览器由用户启动，并暴露 CDP 端口：

```sh
google-chrome --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222
gf external run search items '机械键盘'
```

`GOOFISH_BROWSER=external` 时，CDP 地址从 `GOOFISH_BROWSER_EXTERNAL_CDP` 读取，格式是 `主机:端口`。地址无效或连接失败时，命令直接退出，不启动本机浏览器。

备选：用户有真实浏览器时，无桌面环境也可跑 `gf external login`，在真实浏览器里扫码。步骤见 [Agent 安装指南](agent-install.md) 第 3 节。

命令行一次只在一个外部浏览器上跑一个任务，用文件锁串行。命令结束只断开控制连接，页面、sessionStorage 和人工验证后的上下文继续保留。

## external 命令

| 命令 | 作用 |
|---|---|
| `gf external status` | 检查 CDP 地址是否可达 |
| `gf external run <命令>` | 用外部浏览器执行普通 gf 命令 |
| `gf external login` | 在外部浏览器里扫码登录，确认账号接口有效 |
| `gf external browse --item-id <商品 ID>` | 保留当前详情页，等你完成平台验证 |

组级和子命令级的 `--cdp` 都可以覆盖地址。`login` 和 `browse` 用 `--timeout` 改等待秒数。

`external` 模式的 `item view` 和 `item get` 读商品页自己发出的详情响应，并核对请求和返回的商品 ID。页面加载完之后不会补发详情 API 请求。平台要求验证时，命令以风控退出码 `76` 结束并保留当前页面；在外部浏览器里完成验证后重新查询。不会自动过滑块，也不会自动重试。

首次连接时如果外部浏览器没有登录态，gf 会注入 CLI 保存的 cookie。退出时把允许域名下的 cookie 写回 CLI 登录文件，写入前比较版本，期间的新登录不会被覆盖。完整 cookie 另存为加密的 `external-session.enc`，用来在浏览器重启后恢复会话 cookie。浏览器登录的账号与 CLI 登录态不同时直接报错，不会混用账号。

`gf auth login --qr` 在 `external` 模式下复用常驻页面，并等待新的 cookie 或平台账号接口确认登录成功。

## 环境变量

| 变量 | 作用 |
|---|---|
| `GOOFISH_BROWSER` | 浏览器模式：`managed`（默认）或 `external` |
| `GOOFISH_BROWSER_EXTERNAL_CDP` | external 模式的 CDP 地址：`主机:端口`，默认 `127.0.0.1:9222` |
| `GOOFISH_HEADLESS=1` | managed 模式使用 headless，容易触发风控；无桌面环境装 Xvfb，不要开 |
| `GOOFISH_CHROME_PATH` | managed 模式的浏览器可执行文件 |
| `GOOFISH_CHROME_CHANNEL` | managed 模式的 Playwright channel |
| `GOOFISH_QR_TIMEOUT` | 扫码超时秒数 |
| `GOOFISH_NO_CHROME_BOOTSTRAP=1` | 禁止自动从本机浏览器导入 cookie |
