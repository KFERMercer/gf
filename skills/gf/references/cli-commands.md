# CLI 命令速查

命令清单来自 `gf list-commands`，共 19 条。默认输出 JSON。

每条命令都支持 `--help`，输出用法、全部参数和默认值，例如 `gf message send --help`。

## 账号与环境

| 命令 | 用途 | 副作用 |
|---|---|---|
| `gf auth status` | 查登录态，返回 `{unb, tracknick, nick, valid}`；非空身份字段默认用 `**REDACTED**` 脱敏，当用户明确要求时可用 `--show-sensitive` 显示原值 | 只读。失效时返回 `valid=false` |
| `gf auth refresh` | 刷新登录态，成功后返回与 status 相同的字段（同样脱敏，同样支持 `--show-sensitive`） | 会打开浏览器刷新 cookie，并回写 `cookies.json`。不受 `GOOFISH_AUTO_REFRESH_TOKEN=0` 限制 |
| `gf auth login [source]` | 导入登录态。`--browser auto` 自动探测本机浏览器，`--qr` 扫码，`source` 传 cookie JSON 路径 | 覆盖系统配置目录下的 `cookies.json` |
| `gf auth reset-guard` | 解除本地熔断 | 清本地 guard 状态，不解服务端风控 |

登录态失效的处理步骤见 `references/accounts.md`。

## 商品

| 命令 | 用途 | 关键参数 | 风险 |
|---|---|---|---|
| `gf item list` | 当前账号的在售商品 | `--limit`，默认 50 | 无 |
| `gf item get <item_id>` | 商品详情。默认走 HTTP 直连。设 `GOOFISH_BROWSER=external` 时改读页面响应。登录态过期时，会自动打开浏览器刷新 cookie | 无 | 无 |
| `gf item view <item_id>` | 商品详情。读浏览器页面响应，能看到收藏数、图片列表和卖家回复数据等 | 无 | 无。需要打开浏览器 |
| `gf item publish <title> <desc> [images...] <price>` | 发布商品，自动识别类目并取默认地址 | `--images-json`、`--category-json`、`--location-json`、`--attr`、`--delivery`、`--original-price`、`--post-price`、`--can-self-pickup`、`--dry-run` | 写。`item.write` 默认 1 次/分钟 |
| `gf item update <item_id>` | 改价格、标题、描述、图片、属性 | `--price`、`--title`、`--desc`、`--desc-file`、`--images`、`--attr`、`--clear-attrs`、`--attributes-json`、`--dry-run` | 写。先 `--dry-run` 看差异 |
| `gf item polish <item_id>` | 擦亮商品，消耗当日额度 | `--dry-run` | 写 |
| `gf item delete <item_id>` | 下架或删除商品 | 无 | 写，带风控护栏 |

`item publish` 的图片位置参数要放在价格前面，例如
`gf item publish 标题 描述 a.png b.png 300`。发布必须带 1～9 张图。
图片可以是本地文件，也可以是 `media upload` 返回的收据。

发布前有三项强依赖：`category recommend` 拿 catId，`media upload` 拿图片收据，
`location default` 兜底地址。

## 内容与搜索

| 命令 | 用途 | 备注 |
|---|---|---|
| `gf category recommend <title>` | AI 识别类目，返回 catId 和 catName | 发布前必跑。类目错放会降权 |
| `gf media upload <path>` | 上传图片到闲鱼 CDN，返回 `{url, width, height}` | `media.write` 默认 9 次/分钟。收据可复用 |
| `gf location default` | 账号默认发布地址 | `--longitude`、`--latitude` 可覆盖 |
| `gf search items <query>` | 搜闲鱼商品，买家视角 | `--limit` 限制总条数，`--pages` 限制页数。走浏览器，抗风控；无价格和排序参数 |

诊断限流时，用自家核心词搜一遍，对比卖家视角和买家视角的结果。

`complete=true` 只说明本次抓取没有中途失败。平台结果有没有抓全，要看 `stopped_reason`
和实际返回的 `total`。

`stopped_reason` 的取值：

- `pages_reached`：`--pages` 指定的页数抓完了，后面可能还有结果。
- `last_page`：平台显示没有下一页。
- `limit`：已达到 `--limit` 条。
- `no_new`：下一页没有新商品。

要扩大覆盖，加大 `--pages` 和 `--limit`。

`--limit` 限制跨页去重后的总条数，默认 20，上限 200。`--pages` 限制页数，默认
1，上限 50。到平台末页或达到 `--limit` 时，抓取会提前结束。

输出字段：

| 字段 | 含义 |
|---|---|
| `total` | 已抓回并返回的条数，受 `--limit` 截断 |
| `reported_match_count` | 平台报告的匹配数，可能为 null |
| `pages_total` | 分页控件显示的最大页码，与结果总数无关 |

搜索没有价格和排序参数。按预算筛选时，先放大 `--limit` 和 `--pages`，再在客户端
过滤已抓回的结果。

## 消息

| 命令 | 用途 | 关键参数 | 备注 |
|---|---|---|---|
| `gf message list-chats` | 会话列表，按最近活动倒序 | `--fetch-num` 默认 50、`--watch-secs`、`--timeout`、`--fast`、`--exclude-system` | HTTP 加短时 WS 发现。会话是否完整看 `metadata_status`，不要拿 `has_more` 当依据 |
| `gf message history <cid>` | 某会话的历史消息 | `--limit-per-page` 默认 20，`--limit` 默认 0，表示翻页到底 | 正数只读最近 N 条，保留 `message_id` 和 `created_at` |
| `gf message send <cid> <toid>` | 发消息 | `--text`、`--kind`、`--image-url`、`--image-width`、`--image-height`、`--item-id` | 写。`message.write` 默认 1 次/分钟。消息含外联词时直接拦截 |
| `gf message watch` | 常驻 IM 长连接，事件按 JSONL 输出到 stdout | 无 | Ctrl-C 退出 |

`message send` 发文本时必填 `--text`。发图片用 `--kind image`，
同时给 `--image-url`、`--image-width`、`--image-height`。

## CDP

`gf external` 把浏览器命令接到外部浏览器。
地址默认是 `127.0.0.1:9222`。改地址用 `--cdp 主机:端口`，或设
`GOOFISH_BROWSER_EXTERNAL_CDP=主机:端口`。

| 命令 | 用途 |
|---|---|
| `gf external status` | 检查 CDP 地址是否可达 |
| `gf external run <命令>` | 用外部浏览器执行普通 gf 命令，例如 `gf external run search items 键盘` |
| `gf external login` | 在外部浏览器里扫码登录。`--timeout` 或 `GOOFISH_QR_TIMEOUT` 改等待秒数 |
| `gf external browse --item-id <商品 ID>` | 保留详情页，等你完成平台验证，`--timeout` 改等待秒数 |

`gf external` 和它的子命令都接受 `--cdp`。

`status`、`login`、`browse` 都接受 `--format json|yaml|table|md|csv`，不指定时默认输出 JSON。`external run` 的 `--format` 原样传给内部命令。

## 调用模式速记

发布：
```
auth status → category recommend → media upload (×N) → location default → item publish
```

回消息：
```
auth status → message list-chats → message history → 意图分类并起草 → 用户确认 → message send
```

诊断：
```
auth status → search items (自家核心词) → item view → item get
```

## 写操作预算与错误恢复

- 发布、修改、擦亮、下架共用 `item.write`。消息用 `message.write`。默认各 1 次/分钟。
- 上传用独立的 `media.write`，默认 9 次/分钟。上传收据通过 `--images-json` 复用。
- 命令进程之间共享同一份加锁状态，文件损坏时拒绝写入。
- 本机预算不等于平台额度。平台风控会触发账号熔断，`auth reset-guard` 只改本机状态。
- 发布失败会保留图片、类目、地址和提交状态。遇到 `submission_unknown` 先回读，不要自动重发。
- 搜索抓取中断时 `complete=false`，已抓到的结果仍保留，CLI 以非零码退出。
- 搜索结果的品牌和成色未知时，这两个字段是 null。看 `labels` 里的原始标签，不要按顺序猜属性。

## 错误类型映射

| 错误 | 含义 | 处理 |
|---|---|---|
| `FAIL_SYS_TOKEN_EXOIRED` | `_m_h5_tk` 过期，TTL 10 分钟 | 自动刷 token，Agent 不用干预 |
| `FAIL_SYS_SESSION_EXPIRED` | `cookie2` 失效 | 自动开浏览器点 passport 的“快速进入”。仍失败按 `references/accounts.md` 恢复 |
| `FAIL_SYS_ILLEGAL_ACCESS` | 风控拒绝 | 不要连续重试，会加深风控。按 `references/x5sec-recovery.md` 处理：让用户先登录闲鱼浏览一会儿，Agent 再从浏览器导入 cookie，或停手 2～6 小时 |
| `RateLimitedError` | 本机写预算用尽 | 等下一分钟 |
| `RiskControlError`（`circuit breaker`） | 本地熔断，连续触发风控 | `gf auth reset-guard`，再从浏览器重新导入 cookie |
