# AGENTS.md

这个仓库是 `gf-cli`，闲鱼（goofish）自动化 CLI。用户装好后敲 `gf`，跑发布商品、回复买家、诊断店铺这类操作。

本文只写仓库特有的约束。通用行为规范见全局 `AGENTS.md`，面向人的贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 环境

- Python 3.11 及以上。用 `uv` 管理依赖，不要直接 `pip` 装包。
- 虚拟环境在 `.venv/`。缺依赖时跑 `uv sync --locked --extra dev`。
- 数据目录由 `core/paths.py` 交给 platformdirs 决定。Linux 是 `~/.config/gf`、`~/.local/state/gf`、`~/.cache/gf`，macOS 和 Windows 用原生位置。
- 跑测试：`uv run pytest`。全量约 2 秒。
- 跑全量检查：`python3 scripts/check.py`。它和 CI、发布流程是同一套，会构建 wheel，装到 Python 3.11 和 3.12 上再测一遍。
- lint 配置是 ruff，行宽 100，规则集 `E,F,I,N,UP,B,SIM`。

## 结构

```
gf/
├── src/gf/
│   ├── cli.py        Typer 入口，扫 registry 生成子命令树
│   ├── core/         签名、会话、mtop、浏览器、WebSocket、限流熔断、输出渲染
│   ├── commands/     每个命令一个文件，路径为 <namespace>/<action>.py
│   └── sandbox/      Docker 沙箱，独立入口，不注册进 registry
├── tests/            测试；边界替身集中在 conftest.py
├── scripts/          检查、发布、敏感标识扫描
├── docs/             按主题组织的说明文档
└── skills/gf/        给调用方 Agent 读的技能文档
```

改行为之前先读 `docs/` 里对应的那篇。

## 加一个命令

1. 在 `src/gf/commands/<namespace>/<action>.py` 写函数。
2. 加 `@command(namespace=..., name=..., description=..., strategy=..., columns=[...], write=...)`。
3. 参数用 `typer.Option` 或 `typer.Argument` 声明。
4. 返回 `dict` 或 `list[dict]`，渲染交给 `--format`。

`discover()` 会扫描 `gf.commands` 下的所有模块并触发注册。加完文件就行，不用改别处。

四个字段的含义：

- `namespace` 和 `name` 拼出 CLI 路径，例如 `gf item get`。
- `columns` 是输出契约，决定 table、csv、md 的列顺序。
- `strategy` 决定认证要求，取值 `PUBLIC`、`COOKIE`、`WS`。
- `write=True` 只声明这是写操作。真正的写入必须走 `write_operation(session, bucket)`。

## 写操作护栏

写操作有三道护栏。不要绕过，也不要放宽默认值。

- 限流（`core/limiter.py`）：`item.write` 和 `message.write` 默认每分钟 1 次，`media.write` 默认每分钟 9 次。这是本机预算，不代表平台额度。
- 熔断（`core/guard.py`）：命中 `RiskControlError` 后落盘，默认冷却 10 分钟。旧状态等自然过期，不要顺手清零。
- 响应确认：只有平台返回明确结果才算成功。失败尝试不退预算。结果未知时先回读，不要自动重发。

沙箱里的写操作走同一套护栏。

## 错误与退出码

自定义异常都继承 `GoofishError`。新错误要设 `exit_code`，沿用 sysexits 约定。

| 码 | 含义 |
|---|---|
| 1 | 通用错误 |
| 75 | 限流 |
| 76 | 风控 |
| 77 | 登录态失效 |
| 78 | 签名错误 |
| 79 | 无权限、无结果或被拦截 |

`PartialResultError` 用于操作失败但仍有可消费的数据：先输出数据，再以非零码退出。

## 输出

- 业务代码只返回数据，渲染交给 `core/output.py`。不要直接 `print`，除了 `version` 和 `list-commands` 这类元命令。
- 用户可见的描述、日志、报错用简体中文。函数名和类名用英文。
- 数据缺失时输出 `null`，不要用 0 或空字符串伪装。

## 测试

- 从命令函数或 CLI 入口进，断言发给平台的请求，或者用户看到的结果。
- 替身只放在进程边界，只写在 `tests/conftest.py`：闲鱼网关、本地 WebSocket 服务、浏览器标签页。不要 mock 自己的函数。
- 一条用例说明一件用户在乎的事，例如金额变了、发错会话、登录态被覆盖。
- 不写只能证明代码没变的用例，例如逐条核对常量、文案或内部函数返回值。
- 单条用例超过 10 秒按失败处理，通常说明产品代码在等。
- 修 bug 先写用例，确认它在旧代码上失败，再改。

## 验证顺序

1. `uv run pytest`
2. `.venv/bin/python -m ruff check .`
3. `python3 scripts/check.py`
4. 能跑的命令跑一次真实 CLI，贴输出

`scripts/check.py` 里有一项敏感标识扫描，拦真实账号 ID 和会话 ID。新增示例时用 `<masked-...>` 占位。

## 提交与发布

- 提交信息用 Conventional Commits。`fix` 递增 patch，`feat` 递增 minor。
- 版本号由 release-please 自动维护。不要手改 `pyproject.toml` 的版本，也不要手推 tag。
- 发布走 `publish.yml`，需要对应版本的 tag。不能在 main 上直接跑 publisher。

## 红线

下面这些事不做，也不要在代码里留口子。

- 不提交 cookie、`_m_h5_tk`、IM accessToken，也不提交能复现签名的 fixture。
- 不新增让工具更容易刷单、虚假交易、批量骚扰的功能。
- 不做自动过滑块、自动生成 x5sec 这类绕过平台风控的实现。
- 不读取、不打印用户的真实登录态。

## 命名

重命名或新增标识符时，下面这些是有意保留的，不要跟着改。

- 环境变量统一是 `GOOFISH_*`，尽管命令已经叫 `gf`。
- 平台域名 `goofish.com`、会话后缀 `@goofish`、`wss-goofish.dingtalk.com`。
- 内部标识符 `goofish_page`、`extract_goofish_cookies`、`GoofishError`、`GOOFISH_DOMAINS`。
- 沙箱容器、卷、镜像和 OCI label 仍是 `goofish-sandbox` 系列。改这些会让旧沙箱登录态失效。

数据目录由 platformdirs 决定，环境变量仍是 `GOOFISH_*`。两者不要混。
