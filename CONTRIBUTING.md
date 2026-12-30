# 参与贡献

本文讲环境搭建、加命令的流程、测试和验证要求、合规红线。

## 环境

```bash
git clone https://github.com/KFERMercer/gf
cd gf
uv venv --python 3.11
uv pip install -e ".[dev]"
```

## 验证

```bash
uv run pytest             # 写代码时随手跑，几秒
python3 scripts/check.py  # 提交前跑：和 CI、发布流程完全相同的全部检查
```

单测全绿不等于功能可用。下面三种改动必须做真实验证，证据贴到 PR。

1. 新增 HTTP 命令：用 `gf auth login` 后的真实 cookie 跑一次对应命令，贴出 ret 和 data 的要点。
2. 新增 WebSocket 行为：让 `message watch` 跑起来，实际收到一条远端消息，或向真实 cid 发一条，贴出现场日志。
3. 改签名或风控相关逻辑：手工跑 `gf auth status`，确认旧 cookie 仍有效，新逻辑不触发 `RGV587_ERROR` 或 `FAIL_SYS_USER_VALIDATE`。

“我只是小改”不能跳过这三条。

## 版本与发布

PyPI 侧的版本 PR、验证、合并、tag 和发布由程序完成。触发规则、权限和失败恢复见 [发布流程](docs/releases.md)。

新增自动化不能依赖个人 token，也不能跳过 tag、工件哈希或 PyPI 实装验证。

## 加命令

1. 在 `src/gf/commands/<namespace>/<action>.py` 写一个函数。
2. 加 `@command(namespace=..., name=..., description=..., strategy=..., columns=..., write=...)`。
3. 入参用 `typer.Option` 或 `typer.Argument` 声明。
4. 返回 `dict` 或 `list[dict]`，渲染交给 `--format`。
5. 按下面“测试”一节补用例。
6. 跑一次真实 CLI，把输出贴到 PR。

`registry()` 会扫描 `gf.commands` 下的所有模块，新文件自动被发现，不用改别处。

四个字段的含义：

- `namespace` 和 `name` 拼出 CLI 路径，例如 `gf item get`。
- `columns` 是输出契约，决定 table、csv、md 的列顺序。
- `strategy` 决定认证要求，取值 `PUBLIC`、`COOKIE`、`WS`。
- `write=True` 只声明这是写操作。真正的写入必须走 `write_operation(session, bucket)`。

## 测试

一条用例说明一件用户在乎、出错会造成损失的事。例如金额变了、发错会话、登录态被覆盖。

- 从命令函数或 CLI 入口进，断言发给平台的请求，或用户看到的结果。函数怎么拆分不属于测试内容，重构不应改动测试。
- 替身只放在进程边界，都写在 `tests/conftest.py`：闲鱼网关（独立验签）、本地 WebSocket 服务、浏览器标签页。不要 mock 自己的函数。
- 修 bug 先写用例。先在旧代码上确认它会失败，再改。
- 写完把产品代码改坏一次，比如删掉判断或换掉单位。用例必须失败。改坏了还通过的用例不留。
- 不等真实时间。单条用例超过 10 秒按失败处理，通常说明产品代码在干等。
- 不写只能证明“代码没变”的用例，例如逐条核对常量、文案或内部函数返回值。

## 合规红线

- 任何情况下都不要提交 cookie、`_m_h5_tk`、IM accessToken，也不要提交能复现签名的 JSON fixture。
- 新命令不得让工具更容易做刷单、虚假交易、批量骚扰或规避平台封禁，例如“换设备重登”“免滑块”。
- 风控能用人工解，就走 `gf auth reset-guard` 加浏览器滑块。不要提“自动过滑块”“自动生成 x5sec”这类 PR。
- 示例要脱敏：itemId 可以公开，unb 和 cid 要做掩码。

## 风格

- `ruff check` 零告警，行宽 100。
- 函数名和类名用英文。用户可见的描述、日志和报错用简体中文。
- 代码注释和 docstring 用英文，按英文技术写作的通行规范写。句子短，用主动语态，说清当前行为和约束。
- 公开模块、函数、类和方法都要写 docstring，`ruff` 的 `D` 规则会检查。首行用祈使语气写摘要，以句号结尾。多行 docstring 在摘要后空一行，收尾引号单独成行。
- `tests/` 不要求写 docstring，测试函数名已经说明了行为。
- 注释不记录开发过程，例如尝试过的方案、评审编号和版本起点。也不复述代码本身。
- 文档用简体中文。
