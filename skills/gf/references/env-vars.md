# 环境变量速查表

gf 只读取下表列出的 `GOOFISH_*` 变量。环境变量只影响当前进程。要跨命令使用，先 `export`，或在每条命令前带上。

命令行参数和环境变量同时设置时，命令行参数胜出。

路径变量支持 `~`。数值类变量填非整数时回退到默认值。

## 账号与登录

| 变量 | 作用 | 默认值 |
|---|---|---|
| `GOOFISH_AUTO_REFRESH_TOKEN` | 设为 `0` 时关闭命令里的自动刷新。显式 `gf auth refresh` 不受影响 | 未设置（刷新开启） |
| `GOOFISH_IM_TOKEN` | 直接使用指定的 IM accessToken，不读缓存也不调接口。token 是敏感信息，不要写进日志 | 无 |
| `GOOFISH_NO_CHROME_BOOTSTRAP` | 设为 `1` 时，缺少 `cookies.json` 不从本机浏览器自动导入。不影响显式 `gf auth login` | 未设置 |
| `GOOFISH_QR_TIMEOUT` | `gf auth login --qr` 等待扫码的秒数。非整数时回退到默认值 | `120` |
| `GOOFISH_TOKEN_TTL` | IM accessToken 缓存有效期（秒），最小 60 | `1800` |

## 浏览器

| 变量 | 作用 | 默认值 |
|---|---|---|
| `GOOFISH_BROWSER` | 浏览器模式：`managed` 或 `external`；`managed` 的别名有 `playwright`、`local`、`chrome` | `managed` |
| `GOOFISH_BROWSER_EXTERNAL_CDP` | external 模式的 CDP 地址，`主机:端口` 或 `http(s)://主机:端口` | `127.0.0.1:9222` |
| `GOOFISH_CHROME_CHANNEL` | Playwright channel；`chromium` 用 Playwright 自带的 Chromium，需先 `playwright install chromium`；空串不传 channel | `chrome` |
| `GOOFISH_CHROME_PATH` | managed 模式的浏览器可执行文件路径，优先于 `GOOFISH_CHROME_CHANNEL` | 无 |
| `GOOFISH_HEADLESS` | 设为 `1` 时无窗口启动 managed 浏览器，会提高风控概率。无桌面环境装 Xvfb，不要设 | 未设置（有窗口） |

## 写操作护栏

| 变量 | 作用 | 默认值 |
|---|---|---|
| `GOOFISH_CIRCUIT_BREAK_MINUTES` | 命中风控后的熔断分钟数，最小 1 | `10` |
| `GOOFISH_MEDIA_WRITE_RPM` | `media.write` 每分钟允许的次数，最小 1 | `9` |
| `GOOFISH_WRITE_RPM` | `item.write` 和 `message.write` 每分钟允许的次数，最小 1 | `1` |

这些是本机预算，不代表平台额度。调高前先读 `references/risk-guard.md`。

## 文件路径

| 变量 | 作用 | 默认值 |
|---|---|---|
| `GOOFISH_COOKIES_PATH` | 登录态文件路径 | 配置目录下的 `cookies.json` |
| `GOOFISH_GUARD_PATH` | 熔断状态文件路径 | 状态目录下的 `circuit.json` |
| `GOOFISH_LIMITER_PATH` | 限流状态文件路径 | 状态目录下的 `limiter.json` |

配置目录和状态目录的位置见 [安装、升级与卸载](installation.md) 的“数据目录”。
