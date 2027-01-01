# 架构

gf 只有一个命令注册表。加一个命令只需在 `commands/` 下添一个文件，入口自动生成。这个思路参照 [opencli](https://github.com/jackwener/opencli)。

## 分层

```
形态层    cli.py（Typer 子命令）
             ▲ iter_commands()
Registry  core/registry.py：@command(...) 注册中心
             ▲ discover()
命令层    commands/<ns>/<action>.py：每个命令一个文件
             ▲ call / write_operation / watch
Core 层   core/：签名、会话、mtop 调用、浏览器、WS、限流熔断、输出渲染
```

`core/browser.py` 按 `GOOFISH_BROWSER` 选择 `managed` 或 `external` 模式。external 模式的 CDP 地址由 `core/external_browser.py` 解析，来源是 `GOOFISH_BROWSER_EXTERNAL_CDP`。见 [浏览器模式](browser.md)。
当前命令以 `gf list-commands` 为准。各 core 模块的职责见文件头的 docstring。

## 命令注册

每个命令文件长这样：

```python
from gf.core import Session, Strategy, command
from gf.core.mtop import call

@command(
    namespace="item",
    name="get",
    description="查询闲鱼商品详情（只读）",
    strategy=Strategy.COOKIE,
    columns=["item_id", "title", "price", "seller_nick", "status"],
)
def get(item_id: str) -> dict:
    session = Session.load()
    raw = call(session, api="mtop.taobao.idle.pc.detail",
               data={"itemId": item_id}, version="1.0")
    ...
```

`@command` 的四个字段各有分工：

- `namespace` 和 `name` 拼出 CLI 路径，这里是 `gf item get`。
- `columns` 是输出契约，决定 table、csv、md 的列顺序。
- `strategy` 决定认证要求，取值 `PUBLIC`、`COOKIE`、`WS`。
- `write=True` 只声明这是写操作。真正的写入必须走 `write_operation(session, bucket)`。

## 写操作护栏

写操作有四道护栏。

1. **滑动窗口预算**（`core/limiter.py`）：按账号和业务桶计数。发布、修改、擦亮和下架共用 `item.write`，消息用 `message.write`，两者默认各 1 次/分钟。上传用独立的 `media.write`，默认 9 次/分钟。经营预算通过 `GOOFISH_WRITE_RPM` 配置，媒体预算通过 `GOOFISH_MEDIA_WRITE_RPM` 配置。这是本机预算，不代表平台额度。
2. **熔断**（`core/guard.py`）：所有写端点先检查账号是否处于熔断状态。命中 `RiskControlError` 后状态落盘，默认冷却 10 分钟。旧版共享熔断和预算须自然过期。保存失败时保留原始风控错误，并提示停止写入。
3. **持久化**（`core/local_state.py`）：稳定锁文件覆盖读、检查和原子替换事务，跨 CLI 进程共享。状态损坏时拒绝写入，不静默清零。可以用 `GOOFISH_LIMITER_PATH` 和 `GOOFISH_GUARD_PATH` 把状态指向隔离路径。
4. **响应确认**：MTop 和上传端点都按真实响应判断成功或拒绝。失败尝试不退预算。结果未知时先回读，不自动重发。

## 命令行为契约

下面是几个跨平台差异较大的命令，把当前行为约定写在这里，改代码前先读。

**发布**：发布接受本地图片，也接受通过 `images_json` 传入的 `media_upload` 完整收据。`category_json` 和 `location_json` 接收对应工具返回的已确认 DTO。准备或提交失败时保留收据和准备信息，并分别报告 `not_submitted`、`submission_rejected` 或 `submission_unknown`。返回商品 ID 表示平台已接受（`accepted`）。是否真的保存成功，要由详情和商品列表回读确认。

**搜索**：搜索读取网页实际发出的搜索响应，按 `keyword/pageNumber` 和请求发起代次关联。翻页前清除上一页状态，忽略迟到响应。只有平台控制字段确认的查询结果才进入 `items`，无命中时网页的推荐卡片单独识别。未标明语义的标签保留在 `labels`。品牌、成色这类未知属性返回 `null`，卖家昵称和地域分开返回。翻页失败时保留部分结果，CLI 非零退出，数据和错误一起返回。

**商品详情**：详情只读 `itemDO/sellerDO`，不用埋点字段推测价格和状态。价格 0 和状态码 0 原样保留。`defaultPrice` 布尔值只表达议价类型。分类模型分数只从选中分类或分类卡的复合身份获取，不把其他属性分数当置信度，也不把缺失分数当 0。

**item view**：`managed` 和 `external` 路径共用 `read_item_page`。导航前注册目标请求观察器，校验接口、请求商品 ID、业务状态和响应商品 ID，然后才抽字段。导航和响应等待共用默认 20 秒的截止时间，不用固定等待，也不在页面上下文里调异步 SDK 取数。SDK 刷新 token 的中间响应、导航取消导致的响应体读取，可以等页面后续的自然响应，但不延长截止时间，也不主动补发请求。会话过期、风控和业务拒绝仍是终止结果。响应按完成顺序排队，后到的结果不能覆盖已收到的终止错误。退出时移除监听器，并取消未完成的读取。`managed` 模式下 `item get` 的直签 HTTP 路径不变。

## 实现要点

- **`t` 取真实毫秒**：写 `int(time.time() * 1000)`。写成 `int(time.time()) * 1000` 会把末三位抹成 000。
- **默认地址**：优先用 `selectedPoi`，缺失时用第一个常用地址。发布使用返回的 `selected` DTO，显式地址通过 `location_json` 提供。
- **风控识别**：扫描响应体关键字，命中 `RGV587_ERROR`、`punish` 或 `FAIL_SYS_USER_VALIDATE` 即熔断。
