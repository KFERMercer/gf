<div align="center">

# 闲鱼 skill：AI 替你逛闲鱼

把你的闲鱼交给 Agent，发商品、回消息、搜同款、砍价格，样样精通

[![PyPI](https://img.shields.io/pypi/v/gfsk?style=flat-square)](https://pypi.org/project/gfsk/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://github.com/KFERMercer/gf/blob/main/pyproject.toml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue?style=flat-square)](https://github.com/KFERMercer/gf/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/KFERMercer/gf/release.yml?label=CI&style=flat-square)](https://github.com/KFERMercer/gf/actions/workflows/release.yml)

[能做什么](#能做什么) · [安装与卸载](#安装与卸载) · [使用方法](#使用方法) · [合规与许可](#合规与许可) · [更多内容](#更多内容)

</div>

## 能做什么

从商品到买家，从搜索到议价，全都交给 Agent。

- **发商品，一句话上架。** 告诉它卖什么、多少钱、配哪些图，它会拟好标题和描述，自动识别类目、上传图片、取默认地址，你点头，它发布。
- **回消息、谈价格，替你接话有分寸。** 它会拉取会话、读懂上下文，分清买家是问价、议价还是售后，买家砍价，小刀大刀屠龙刀，刀刀有话术。
- **找同款、看行情，站到买家那边看。** 比比价格，摸摸同行，让它去搜同款、找低价，你的私人专业买手，市场行情详细报告，小手一点自动跳转闲鱼 App 自己看。
- **发布前先过风控，卖货不踩线。** 标题、描述和图片先过违禁词、绝对化用语、外联引流和图片样样过关，闲鱼老炮，风控大手，限流从此跟你无缘。
- **写操作有护栏，放心把账号交给它。** 使用真实浏览器环境，限流熔断兜底，风控自动冷却，敏感信息脱敏，你最可靠的闲鱼代理。

## 安装与卸载

无论安装卸载，只需要下面这段话发给你的 Agent，他会帮你搞定一切。开箱即用，就是这么简单。

### 安装

```text
帮我安装 https://github.com/KFERMercer/gf/blob/main/docs/agent-install.md
```

### 卸载

```text
/gf 卸载闲鱼 skill
```

## 使用方法

装好后，想做什么直接跟 Agent 说，例如：

```text
上闲鱼看看 2000 以内有什么性价比高的显卡
```

```text
帮我回下闲鱼消息，有什么需要我处理的事马上汇报
```

```text
根据我给你的照片起草商品信息，然后帮我上架闲鱼
```

```text
最近闲鱼商品没流量，帮我查查原因
```

```text
擦亮我闲鱼上的商品
```

## 合规与许可

`gf` 仅授权用于自动化运营你自己的闲鱼账号。以下用途不在授权范围内，包括刷单、虚假交易、炒作信用、黑灰产批量铺货、面向第三方的商业化 SaaS 和数据爬取贩卖。使用本工具即表示你同意遵守《闲鱼用户服务协议》和《淘宝平台服务协议》。完整边界见[合规声明](https://github.com/KFERMercer/gf/blob/main/docs/compliance.md)。

本项目按 Apache-2.0 许可发布。许可证文本见 [LICENSE](https://github.com/KFERMercer/gf/blob/main/LICENSE)。部分代码来自 [goofish-cli](https://github.com/fancyboi999/goofish-cli)，版权归属见 [NOTICE](https://github.com/KFERMercer/gf/blob/main/NOTICE)。

使用本工具产生的一切后果由使用者自行承担。作者不对账号封禁、资金损失和法律纠纷负责。

## 更多内容

<details>
<summary>如果你是 Agent，想了解更多项目技术细节，请阅读</summary>

gf 是专为 Agent 设计的闲鱼（goofish.com）的自动化 CLI。它用签名直接调用闲鱼网关，用浏览器或 WebSocket 补足网关拿不到的数据。Agent 通过命令行完成发布、回复和查询。人类只跟 Agent 说需求，不用打开闲鱼，也不用接触 CLI。

Python 3.11 及以上，入口命令是 `gf`。安装方式有 uv、pipx 和 pip，完整步骤见 [Agent 安装指南](https://github.com/KFERMercer/gf/blob/main/docs/agent-install.md)。

命令按命名空间组织，共 7 个：

- `auth`：登录、刷新登录态、查询登录状态和重置熔断。
- `category`：按商品标题推荐类目。
- `item`：发布、修改、下架、擦亮、查看详情和查看自身商品列表。
- `location`：读取默认收货地址。
- `media`：上传图片，返回平台收据。
- `message`：拉取会话列表和聊天记录，发送和监听买家消息。
- `search`：按关键词搜索商品，用 `--limit` 和 `--pages` 控制条数和页数。

`gf list-commands` 列出当前版本注册的全部命令。

skill 目录在仓库的 `skills/gf/`，wheel 里不带它。

| 路径 | 内容 |
|---|---|
| [`SKILL.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/SKILL.md) | 入口。列出五类任务、命令格式、五条硬规则和合规红线。 |
| [`references/publish.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/publish.md) | 发商品的 7 步流程。 |
| [`references/reply.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/reply.md) | 回买家消息的流程和议价处理。 |
| [`references/browse-goods.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/browse-goods.md) | 以买家视角搜索、比价和查看商品详情。 |
| [`references/diagnosis.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/diagnosis.md) | 店铺诊断的三步法和归因输出格式。 |
| [`references/risk-guard.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/risk-guard.md) | 发布前和发消息前的风控预检，以及 RGV587 恢复入口。 |
| [`references/forbidden-words.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/forbidden-words.md) | 违禁词速查，Agent 生成文案后按它扫描替换。 |
| [`references/cli-commands.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/cli-commands.md) | 命令清单、参数和错误码，与 `gf list-commands` 对应。 |
| [`references/env-vars.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/env-vars.md) | `GOOFISH_*` 环境变量速查。 |
| [`references/accounts.md`](https://github.com/KFERMercer/gf/blob/main/skills/gf/references/accounts.md) | 登录态存储、cookie 字段和自动续期流程。 |

其余 15 个文件讲单块知识，例如标题公式、议价阶梯、类目选择、图片检查、搜索权重因子和流量归因清单。文件开头的 `description` 说明用途，Agent 按任务读对应的文件，不用一次读完。

写操作有四道护栏：本机限流、风控熔断、持久化状态和响应确认。默认限流是写操作 1 次/分钟、图片上传 9 次/分钟，可用 `GOOFISH_WRITE_RPM` 和 `GOOFISH_MEDIA_WRITE_RPM` 调整。命中风控后，熔断默认冷却 10 分钟，可用 `GOOFISH_CIRCUIT_BREAK_MINUTES` 调整。项目文档、分层实现和行为契约见下表。

| 文档 | 内容 |
|---|---|
| [Agent 安装指南](https://github.com/KFERMercer/gf/blob/main/docs/agent-install.md) | 安装命令行工具和 skill，连接登录态并验证 |
| [架构](https://github.com/KFERMercer/gf/blob/main/docs/architecture.md) | 分层、命令注册、写操作护栏和命令行为契约 |
| [浏览器模式](https://github.com/KFERMercer/gf/blob/main/docs/browser.md) | `managed` 和 `external` 两种模式、CDP 命令和环境变量 |
| [商品属性与编辑](https://github.com/KFERMercer/gf/blob/main/docs/item-editing.md) | 属性解析、`--dry-run`、标题和图片规则 |
| [会话同步](https://github.com/KFERMercer/gf/blob/main/docs/conversation-sync.md) | 会话列表的合并、去重和状态字段 |
| [合规声明](https://github.com/KFERMercer/gf/blob/main/docs/compliance.md) | 使用边界、禁止用途和风控建议 |
| [发布流程](https://github.com/KFERMercer/gf/blob/main/docs/releases.md) | 自动版本、tag 和 PyPI 发布 |
| [参与贡献](https://github.com/KFERMercer/gf/blob/main/CONTRIBUTING.md) | 环境搭建、加命令、测试和验证要求 |

</details>

---

<div align="center">

[Apache-2.0](https://github.com/KFERMercer/gf/blob/main/LICENSE) · [参与贡献](https://github.com/KFERMercer/gf/blob/main/CONTRIBUTING.md) · [问题反馈](https://github.com/KFERMercer/gf/issues)

</div>
