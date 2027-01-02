---
description: |
    全能的闲鱼 skill，底层是 gfsk 命令行工具。何时激活：
    用户提到闲鱼、咸鱼、xianyu、xy、goofish、gf、二手、挂闲置、回买家消息、发商品到闲鱼，
    或问 gf 怎么用、有哪些能力。覆盖浏览、发布商品、回复买家消息、风控合规预检、店铺和商品诊断等任务。
name: gf
---
# gf

## 覆盖的任务

先读对应文件，再动手。

| 用户想做什么 | 读 |
|---|---|
| 发商品、上架、改价、擦亮、下架 | `references/publish.md` |
| 发布前检查、这话能不能说、被限流了怎么办 | `references/risk-guard.md` |
| 作为买家找东西、比价、看商品详情 | `references/browse-goods.md` |
| 回复消息、议价、催付、售后 | `references/reply.md` |
| 店铺没流量、曝光掉了、查原因 | `references/diagnosis.md` |

这些任务可以组合使用。发布前和发消息前都要先过 `references/risk-guard.md`。

## 怎么调用

命令格式是 `gf <子命令> [参数]`。

```bash
gf auth status
```

`--format` 可选 `json`（默认）、`yaml`、`table`、`md`、`csv`。

每个子命令都支持 `--help`，输出用法、全部参数和默认值。
参数名拿不准时先跑一遍，例如 `gf item publish --help`，不要靠猜。

命令清单、参数、调用模式和错误码见 `references/cli-commands.md`。

## 硬规则

1. 任何写操作前先跑 `gf auth status`。token 过期还继续写，只会白忙一场。
2. 所有写操作都有速率限制。`item.write` 和 `message.write` 默认 1 次/分钟，
   `media.write` 9 次/分钟。不要短时间连发。
3. 所有对外发送都先让用户确认文案，发商品和发消息都一样。不要自动提交。
4. 登录态失效时，自己刷新、自己登录，不要让用户去跑命令。步骤见 `references/accounts.md`。
5. 触发 RGV587 后不要连续重试。恢复步骤见 `references/x5sec-recovery.md`。

## 合规红线

以下请求直接拒绝，说明原因，不要找绕过路径：

- 刷单、虚假交易、伪造物流
- 批量伪造设备 ID、绕过滑块验证、规避封号
- 针对闲鱼平台的 SaaS 化转售
- 恶意评价、敲诈话术、外联引流（微信、VX、威信、V 信等）

## 浏览器依赖

`item view`、`search items`，以及登录态过期时的免密刷新都要浏览器。
其余命令走 HTTP 或 WebSocket，例如 `message list-chats` 和 `message history`。

Linux 没有桌面时，先装 Xvfb 虚拟显示。gf 检测到没有 `DISPLAY` 且系统装了 Xvfb 时
会自动启动它，浏览器按有窗口模式运行。不要设 `GOOFISH_HEADLESS=1`。

需要浏览器时，按下面的顺序用第一个当前可用的。用户没指定浏览器时不用问，自己决定。
第 1 项不可用、本机也没有 Chromium 系浏览器时，报告用户，然后装 Playwright 自带的 Chromium。

1. 默认 CDP 连接，缺省地址为 `127.0.0.1:9222`。先跑 `gf external status`：`ready` 为 `true`
   就用 `gf external run <命令>`，否则走第 2 项。地址变了就加 `--cdp 主机:端口`，或设
   `GOOFISH_BROWSER_EXTERNAL_CDP=主机:端口`。
2. 系统 Chrome。这是默认值，直接跑命令，不用设变量。
3. 系统中其他 Chromium 系浏览器，例如 `/usr/bin/chromium`、`msedge`、`chrome-beta`。
   用 `GOOFISH_CHROME_PATH` 指向可执行文件，或用 `GOOFISH_CHROME_CHANNEL` 指定
   Playwright 认识的 channel 名。环境里已有这个浏览器时用它，省掉下载浏览器。
4. Playwright 自带的 Chromium。设 `GOOFISH_CHROME_CHANNEL=chromium`。
   没下载过时报告用户，然后跑 `playwright install chromium`。`playwright` 不在 `PATH` 时，
   用 gf 所在环境的 Python 跑 `python -m playwright install chromium`。

第 3 项和第 4 项需要环境变量。环境变量只影响当前进程，每条开浏览器的命令都要带上。
`GOOFISH_CHROME_PATH` 和 `GOOFISH_CHROME_CHANNEL` 同时设置时，前者优先。
`gf` 只启动 Chromium 系浏览器。Playwright 的 Firefox 和 WebKit 用不了。

第 2 到第 4 项是否可用，只能看命令输出。报下面的错就换下一项。

| 报错 | 原因 | 下一步 |
|---|---|---|
| `Chromium distribution 'chrome' is not found at ...` | 没装系统 Chrome | 换第 3 项或第 4 项 |
| `Executable doesn't exist at ...` | 自带的 Chromium 没下载 | 跑 `playwright install chromium`，或换第 3 项 |
| `Unsupported chromium channel ...` | channel 名写错，Playwright 直接抛异常 | 换成 Playwright 认识的 channel 名 |

只有浏览器启动失败才换项，退出码是 1。

风控 76、登录态失效 77、限流 75 跟浏览器无关。不要换项，也不要重试。

用户点名了浏览器或可执行文件时，按用户说的设 `GOOFISH_CHROME_CHANNEL` 或
`GOOFISH_CHROME_PATH`，跳过上面的顺序。路径不存在会报
`GOOFISH_CHROME_PATH points to a browser that does not exist`，直接报告用户，不要回退。

登录态过期时，HTTP 命令会尝试开浏览器做免密刷新，没有浏览器就以 77 退出。
`gf auth refresh` 也要求可用浏览器，没有就直接报错，不访问闲鱼。
退出码 77 按 `references/accounts.md` 恢复。`GOOFISH_AUTO_REFRESH_TOKEN=0` 只关掉
命令里的自动回退，显式刷新和登录不受影响。

## 参考文件

| 文件 | 内容 |
|---|---|
| `references/accounts.md` | 登录态、cookie 字段 |
| `references/bargain-ladder.md` | 议价三档和话术 |
| `references/browse-goods.md` | 买家视角搜索、比价和商品详情 |
| `references/category-selection.md` | 类目选择和错放代价 |
| `references/cli-commands.md` | 19 条命令的语法、参数、调用模式和错误码 |
| `references/common-pitfalls.md` | 发布常见坑和反馈循环 |
| `references/concepts.md` | 闲气值、流量池、擦亮、限流、违规类型 |
| `references/diagnosis.md` | 诊断三步法和归因输出格式 |
| `references/diagnosis-workflow.md` | 四条诊断路径 |
| `references/env-vars.md` | 环境变量速查表 |
| `references/external-contact-keywords.md` | 外联词正则和合规替换 |
| `references/forbidden-words.md` | 违禁词和绝对化词表 |
| `references/image-checklist.md` | 图片硬性规则和上传流程 |
| `references/installation.md` | 安装入口、升级和卸载 |
| `references/intent-classification.md` | 买家意图分类 |
| `references/publish.md` | 发布流程，从信息收集到确认发布 |
| `references/publish-red-lines.md` | 发布行为红线和检查清单 |
| `references/rank-factors.md` | 搜索排名因子 |
| `references/reply.md` | 回消息流程，从拉会话到发送 |
| `references/risk-guard.md` | 三道闸门和拒绝框架 |
| `references/title-formula.md` | 标题五段式和描述骨架 |
| `references/tone-guide.md` | 卖家语气调教 |
| `references/traffic-drop-causes.md` | 流量下跌归因清单 |
| `references/x5sec-recovery.md` | RGV587 风控恢复步骤 |

## 工作流惯例

多步任务中途汇报进度：上一步做了什么，下一步准备做什么。闲鱼任务通常 3～6 步。
