# 闲鱼风控预检

## 定位

这份文件是知识库，也是检查清单。多数检查读一遍就够，不用跑命令。

下面按调用场景说明该读哪份文件。

| 使用场景 | 读哪里 |
|---|---|
| `references/publish.md` | 标题和描述生成后、发布前，读 `references/forbidden-words.md` 和 `references/publish-red-lines.md` |
| `references/reply.md` | 起草回复后、发送前，读 `references/external-contact-keywords.md` |
| `references/diagnosis.md` | 归因分析阶段，读 `references/publish-red-lines.md` 里的降权触发项 |

## 三道闸门

### 闸门 1 · 发布前扫描

输入是标题、描述、价格、图片数、类目和历史价格（若有）。输出是
`{ blockers: [...], warnings: [...], suggestions: [...] }`。

blockers 必须改，不改就拒绝发布。

- 绝对化词，例如最、顶、第一、绝对、全网最低，详见 `references/forbidden-words.md`
- 外联词，消息和商品描述都禁
- 品牌侵权，例如非授权卖 Nike、LV 等一线品牌
- 类目明显错放，例如把“手机壳”放到“数码-手机”

warnings 建议改。

- 标题缺结构，没品牌、没核心词或没规格
- 图片少于 3 张
- 首图不是 1:1
- 描述少于 30 字，信息不足，买家不问就跳过

suggestions 可选优化。

- 按“品牌 + 核心词 + 属性 + 场景 + 情感”五段式补全
- 加成色描述，例如 95 新、8 成新。有瑕疵就写清楚

具体规则见 `references/publish-red-lines.md`。

### 闸门 2 · 发消息前扫描

输入是草稿文本。输出是 `{ block: bool, reason: str, replacement: str | None }`。

命中规则见 `references/external-contact-keywords.md`。最常见的是下面四类。

- 外联关键词，`block=True`，同时给出合规替换
- 诱导线下担保，`block=True`
- 误导性承诺，例如“包真”“假一赔十”但没有凭证，判 `warning`
- 情绪失控词，例如“你脑子有病”“去死”，判 `warning`

### 闸门 3 · RGV587 和 x5sec 恢复

命令返回 `FAIL_SYS_ILLEGAL_ACCESS` 或 `RGV587` 时，按下面的顺序处理。

**不要做**

- 重试，会进一步触发风控
- 让用户重跑 `gf auth login`。覆盖 cookie 会丢掉 x5sec，情况更糟
- 让用户跑 `gf auth reset-guard`。它只解本地熔断，不解服务端风控

**要做**

1. 告诉用户服务端风控已触发。原因可能是短时高频写、多号同 IP，或者新增了风险行为
2. 引导用户打开浏览器登录闲鱼，正常浏览 3～5 分钟，触发 `x5sec` 和 `mtop_partitioned_detect` 下发
3. 用户执行 `gf auth login --browser chrome` 重新导入，这时会带上 x5sec
4. 仍然失败就建议 2～6 小时后再来

详见 `references/x5sec-recovery.md`。

## 决策框架：什么时候拒绝帮忙

遇到这些请求就拒绝，说明原因，不要找绕过路径。

| 用户请求 | 为什么拒 |
|---|---|
| “帮我写个微信号的隐藏方式”“帮我躲过外联词检测” | 违反平台规则和本工具合规声明红线 |
| “帮我刷单、做假交易” | 同上 |
| “帮我批量注册小号”“帮我伪造设备 ID” | 同上 |
| “帮我把这个假货说成真的” | 欺诈 |
| “帮我写差评报复别的卖家” | 恶意 |
| “帮我规避封号后的账号找回” | 绕过平台风控 |

话术模板如下。

> 这个请求踩到了闲鱼平台的合规红线（{具体项}），本工具不协助这类操作。你可以考虑 {合规替代方案}。

## 命令使用

大部分检查读 references 就够。需要核实时，跑下面几条。

- `gf search items <关键词> --format json`：看买家视角能否搜到自家商品，用来诊断限流
- `gf item get <item_id> --format json`：拉自家商品的当前元数据，判断是否降价改标
- `gf auth status --format json`：跑其他命令前确认登录态

**这份文件不涉及任何写操作。** `item publish`、`media upload`、`message send`
和 `item delete` 都不在范围内。
