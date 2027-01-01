# 买家视角浏览商品

## 定位

纯读流程：搜索、读详情、做对比。gf 没有下单、付款和加购命令。用户看中哪件，自己打开商品链接，在 App 里买。

## 触发场景

用户典型输入：

- “帮我找找 300 以内的机械键盘”
- “这个卖家靠谱吗”
- “这几个链接哪个划算”

## 流程

### 确认登录态

先跑 `gf auth status`。字段含义、刷新和失效处理见 `references/accounts.md`。

浏览不要求 `valid=true`。`valid=false` 时先跑搜索，不要直接停下。搜索以退出码 `77` 结束，或者 `errors[0].error_type` 是 `authentication_required`，也按登录态失效处理，恢复步骤见 `references/accounts.md`。

### 搜索

```bash
gf search items "<关键词>"
```

关键词用“品类 + 型号或规格”，例如“机械键盘 87 键”。不要把整句话当关键词。

平台每页约 30 条。`--limit` 是跨页去重后的总条数，默认 20，上限 200。结果不够时，同时加大 `--limit` 和 `--pages`。只加大 `--pages` 而不动 `--limit`，第一页抓完就停在 20 条。

搜索没有价格和排序参数，返回顺序是平台的默认顺序，`rank` 从 1 开始。

### 查看抓取质量

先看这几个字段：

| 字段 | 含义 |
|---|---|
| `total` | 返回的条数，不是平台匹配数 |
| `reported_match_count` | 平台报告的匹配数，可能为 `null`，和 `total` 不是一回事 |
| `pages_fetched` | 实际抓了几页 |
| `pages_total` | 分页控件显示的最大页码，不是结果总数，可能为 `null` |
| `complete` | `true` 表示本次抓取中途没有失败 |
| `stopped_reason` | 停在哪一步，取值见 `references/cli-commands.md` |
| `result_kind` | 结果类型，取值 `search`、`related_search`、`empty` |

`result_kind` 为 `related_search` 时，平台返回的是相似商品，不是精确命中，跟用户说明。`result_kind` 是 `empty` 时，关键词没有直接结果。`recommendations_present` 为 `true` 只说明页面有推荐位，JSON 里没有推荐内容，不要当成搜索命中。

`complete=false` 时，已抓到的结果还在，CLI 以非零码退出。`stopped_reason` 此时可能是 `error`、`blocked`、`auth_required` 或 `stale`，看 `errors[0].error_type` 判断原因，再决定重试、换词还是缩小范围。

分页中途遇到风控拦截以 `76` 退出；首页验证码、页面结构异常以 `1` 退出。

### 筛选

返回字段的含义：

| 字段 | 含义 |
|---|---|
| `item_id`、`title`、`url` | 商品 ID、标题、链接。ID 用来查详情 |
| `price` | 现价，带 `¥`，例如 `¥199`，可能为 `null` |
| `original_price` | 划线原价，可能为 `null` |
| `condition`、`brand` | 成色、品牌，搜索时通常为 `null` |
| `location`、`seller_nick` | 卖家所在地、卖家昵称，可能为 `null` |
| `badge` | 平台标签，例如“卖家信用极好”“回复超快” |
| `labels` | 原始标签列表，元素含 `group`、`type`、`text` |
| `extra` | 标签文本拼成的字符串，用竖线分隔，适合做关键词筛选 |

搜索结果的 `attributes` 常为空 `{}`，成色和品牌也常为 `null`。成色、品牌优先从 `labels` 的 `text` 读，不要按标签顺序猜属性。

`labels` 的 `group` 和 `type` 取值会随页面变，一律以 `text` 为准。`text` 里常有“N 人想要”和卖家信用标签。

按用户给的条件筛：预算、成色、品牌、地区，都在客户端做。价格带 `¥`，先判空，再去掉符号比较。

覆盖不够时，换同义词或型号名再搜一次。一次搜索只代表一个关键词的当前结果。

### 查看详情

只对候选商品调用 `item view`，不要逐条查全部结果。

```bash
gf item view <item_id>
```

`item view` 读商品页发出的详情响应，能看到收藏数、浏览量、图片列表和卖家回复数据。常用字段：

| 字段 | 含义 |
|---|---|
| `price` | 现价，带 `¥` |
| `original_price` | 划线原价，不带 `¥`，取不到时是空字符串 |
| `price_kind` | `fixed` 或 `negotiable`，后者表示可议价 |
| `status` | 商品状态，例如 `在线` |
| `description` | 商品描述 |
| `condition`、`brand` | 成色、品牌 |
| `sku_list` | 规格列表，可能为 `null`。每项含 `label`、`price`（字符串）、`quantity`（数字） |
| `want_count`、`browse_count`、`collect_count`、`image_count` | 想要人数、浏览数、收藏数、图片数量，都是字符串 |
| `image_urls` | 图片链接列表 |
| `seller_name` | 卖家昵称 |
| `seller_credit` | 芝麻信用等级，例如 `信用极好` |
| `reply_ratio_24h` | 24 小时回复率，例如 `93%` |
| `reply_interval` | 平均回复时长，例如 `1小时` |
| `seller_item_count` | 卖家在售商品数，数字 |
| `seller_url` | 卖家主页 |

取不到值时，`original_price`、`condition`、`seller_score` 是空字符串，`seller_credit`、`seller_item_count` 等是 `null`。`original_price` 有时返回 `"0"`，不是有效原价。

`item view` 的卖家昵称叫 `seller_name`，`item get` 叫 `seller_nick`。

`gf item get <item_id>` 默认走 HTTP 直连，`GOOFISH_BROWSER=external` 时改读页面响应。它的字段少一些，没有收藏数、回复率和图片列表，格式也不同：价格不带 `¥`，`want_count` 和 `browse_count` 是数字，缺失值用 `null` 而不是空字符串。对比多件商品时用同一个命令，不要混用格式。

`external` 模式下，平台要求人工验证时 `item view` 以风控退出码 `76` 结束，页面会保留。跑 `gf external browse --item-id <item_id>` 等你完成验证，再重新查询。不要连续重试。

### 汇总

挑出符合用户条件的商品，按用户的条件排序。每件附上链接、价格、首图和影响判断的字段。可疑点单独列出，写清证据。

链接每件给两条：

1. 原始链接：直接用搜索结果的 `url` 字段。
2. 移动端链接（也叫 H5 链接）：用 `item_id` 拼，格式是 `https://h5.m.goofish.com/item?id=<item_id>`。汇总里统一叫“移动端链接”。

另有 App 直达 scheme：`fleamarket://item?id=<item_id>`。因为 H5 链接本身就能在移动端拉起 App，所以这条很少用。仅在用户要求时再给。

首图是 `image_urls` 的第一张，每件只附这一张。先下载到本地，再放进报告。

```bash
mkdir -p /tmp/gf-goods
curl -fsSL -o /tmp/gf-goods/<item_id>.jpg "<首图链接>"
file /tmp/gf-goods/<item_id>.jpg
```

先确认 `file` 的输出是图像格式，再按结果定扩展名。`curl -f` 只在状态码出错时失败，拿到 200 的 HTML 错误页也算成功。没有 `file` 就看文件大小，错误页只有几百字节。

下载失败时，在这件商品下面写“首图取不到”并附上原始链接。不要用占位图，也不要拿别的商品图顶替。

图片只用来展示。下载完不要读图片内容，省上下文。

## 判断商品和卖家

| 看什么 | 字段 | 怎么判断 |
|---|---|---|
| 价格 | `price` 对比 `original_price` 和同类结果 | 明显低于同类要问原因 |
| 描述 | `description` | 找“暗病”“不议价”“外地不发货”这类说法 |
| 成色 | `condition` | 和用户能接受的范围比 |
| 卖家信用 | `seller_credit`、`seller_score` | 等级低要提醒 |
| 热度 | `collect_count`、`want_count` | 收藏多说明关注度高，不等于东西好 |
| 图片 | `image_urls`、`image_count` | 首图放进报告；图里内容不读 |

同类结果按 `price` 看价格区间。用中位数比，只看最低价不稳。`original_price` 是划线价，不代表历史成交价。

卖家主动要求加微信、线下交易或先付定金，是平台外的交易路径。提醒用户不要走，这类交易没有平台保障。

## 限制

- 搜索和 `item view` 走浏览器。外部浏览器用 `gf external run search items "<关键词>"` 或 `gf external run item view <item_id>`。
- 搜索没有来源筛选，也看不到销量。
- 每页约 4～5 秒。
- 比价结论只基于已抓到的结果，不是全量。跟用户说明关键词和页数。
- 搜索触发验证码或 RGV587 时不要连刷，按 `references/x5sec-recovery.md` 处理。

## 相关文件

- `references/cli-commands.md`：`search items`、`item view`、`item get` 的参数和错误码
- `references/accounts.md`：登录态和环境变量
- `references/x5sec-recovery.md`：风控恢复步骤
- `docs/browser.md`：浏览器模式与环境变量
